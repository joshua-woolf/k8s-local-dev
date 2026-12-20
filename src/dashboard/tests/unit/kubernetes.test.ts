import type { V1Ingress, V1Service, V1EndpointSlice } from '@kubernetes/client-node'
import assert from 'node:assert/strict'
import { test } from 'bun:test'
import { KubernetesService } from '../../server/services/kubernetes.ts'

function createService({ ingresses = [], services = [], endpointSlices = [] }: {
  ingresses?: V1Ingress[]; services?: V1Service[]; endpointSlices?: V1EndpointSlice[]
} = {}) {
  return new KubernetesService({
    networkingApi: { listIngressForAllNamespaces: async () => ({ items: ingresses }) },
    coreApi: { listServiceForAllNamespaces: async () => ({ items: services }) },
    discoveryApi: { listEndpointSliceForAllNamespaces: async () => ({ items: endpointSlices }) },
  })
}

test('returns only explicitly enabled ingresses with endpoint readiness', async () => {
  const service = createService({
    ingresses: [
      {
        metadata: {
          name: 'dashboard',
          namespace: 'dashboard',
          annotations: {
            'localdev.dashboard/enabled': 'true',
            'localdev.dashboard/name': 'Dashboard',
            'localdev.dashboard/credentials': 'none',
          },
        },
        spec: {
          rules: [{
            host: 'dashboard.k8s.localhost',
            http: { paths: [{ pathType: 'Prefix', backend: { service: { name: 'dashboard' } } }] },
          }],
          tls: [{ hosts: ['dashboard.k8s.localhost'] }],
        },
      },
      { metadata: { name: 'private', namespace: 'dashboard' }, spec: { rules: [] } },
    ],
    endpointSlices: [{
      addressType: 'IPv4',
      metadata: {
        namespace: 'dashboard',
        labels: { 'kubernetes.io/service-name': 'dashboard' },
      },
      endpoints: [{ addresses: [], conditions: { ready: true } }],
    }],
  })

  const items = await service.getDashboardItems()

  assert.equal(items.length, 1)
  assert.equal(items[0].name, 'Dashboard')
  assert.equal(items[0].status, 'ready')
  assert.equal(items[0].credentialProfile, 'none')
  assert.equal(items[0].hasCredentials, false)
  assert.deepEqual(items[0].urls, ['https://dashboard.k8s.localhost'])
})

test('only advertises credentials for profiles backed by a Secret', async () => {
  const profiles = ['clickhouse', 'pgadmin', 'postgres', 'valkey', 'grafana', 'none', 'unknown', 'constructor']
  const service = createService({
    services: profiles.map(name => ({
      metadata: {
        name, namespace: 'data',
        annotations: { 'localdev.dashboard/enabled': 'true', 'localdev.dashboard/credentials': name },
      },
    })),
  })
  const items = await service.getDashboardItems()
  assert.deepEqual(items.filter(item => item.hasCredentials).map(item => item.name),
    ['clickhouse', 'pgadmin', 'postgres', 'valkey'])
})

test('builds port-forward instructions for annotated cluster services', async () => {
  const service = createService({
    services: [{
      metadata: {
        name: 'postgres-rw',
        namespace: 'data',
        annotations: {
          'localdev.dashboard/enabled': 'true',
          'localdev.dashboard/name': 'PostgreSQL',
          'localdev.dashboard/category': 'Data',
        },
      },
      spec: { ports: [{ name: 'postgresql', port: 5432 }] },
    }],
    endpointSlices: [{
      addressType: 'IPv4',
      metadata: {
        namespace: 'data',
        labels: { 'kubernetes.io/service-name': 'postgres-rw' },
      },
      endpoints: [{ addresses: [], conditions: {} }],
    }],
  })

  const [item] = await service.getDashboardItems()

  assert.equal(item.status, 'ready')
  assert.equal(item.hasCredentials, false)
  assert.equal(item.connections[0].endpoint, 'postgres-rw.data.svc.cluster.local:5432')
  assert.ok(item.connections[0].command)
  assert.match(item.connections[0].command, /port-forward service\/postgres-rw 5432:5432$/)
})

test('uses an explicitly advertised host endpoint without constructing commands', async () => {
  const service = createService({
    services: [{
      metadata: {
        name: 'kafka-external-bootstrap',
        namespace: 'data',
        annotations: {
          'localdev.dashboard/enabled': 'true',
          'localdev.dashboard/name': 'Kafka',
          'localdev.dashboard/host': 'kafka.k8s.localhost',
          'localdev.dashboard/port': '9094',
          'localdev.dashboard/protocol': 'kafka',
        },
      },
      spec: { ports: [{ port: 9094 }] },
    }],
  })

  const [item] = await service.getDashboardItems()

  assert.deepEqual(item.connections, [{ label: 'KAFKA', endpoint: 'kafka.k8s.localhost:9094' }])
})

test('includes certificate health, a pod failure reason and application log targets', async () => {
  const service = createService({
    ingresses: [{
      metadata: { name: 'demo', namespace: 'applications', annotations: { 'localdev.dashboard/enabled': 'true' } },
      spec: {
        rules: [{ host: 'demo.k8s.localhost', http: { paths: [{ pathType: 'Prefix', backend: { service: { name: 'demo' } } }] } }],
        tls: [{ hosts: ['demo.k8s.localhost'] }],
      },
    }],
  })
  service.coreApi.listNamespacedPod = async () => ({ items: [{
    metadata: { name: 'demo-1', labels: { 'localdev.app': 'demo' } },
    status: { containerStatuses: [{ image: 'demo', imageID: '', name: 'app', ready: false, restartCount: 0, state: { waiting: { reason: 'ImagePullBackOff' } } }] },
  }] })
  service.customApi = { listClusterCustomObject: async () => ({ items: [{
    metadata: { namespace: 'applications' }, spec: { dnsNames: ['demo.k8s.localhost'] },
    status: { conditions: [{ type: 'Ready', status: 'False', reason: 'Issuing' }] },
  }] }) }
  const [item] = await service.getDashboardItems()
  assert.deepEqual(item.logs, ['demo-1'])
  assert.equal(item.reason, 'ImagePullBackOff')
  assert.ok(item.certificate)
  assert.equal(item.certificate.ready, false)
  assert.equal(item.certificate.reason, 'Issuing')
})
