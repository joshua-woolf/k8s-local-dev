import type { V1EndpointSlice, V1Ingress, V1Service, V1ObjectMeta } from '@kubernetes/client-node'
import type { Service } from '../../api.ts'
import { CoreV1Api, CustomObjectsApi, DiscoveryV1Api, KubeConfig, NetworkingV1Api } from '@kubernetes/client-node'
import { trace } from '@opentelemetry/api'
import { credentialProfiles } from './credentials.ts'

const annotationPrefix = 'localdev.dashboard/'

interface Certificate {
  metadata: V1ObjectMeta
  spec: { dnsNames?: string[] }
  status?: { notAfter?: string; conditions?: { type: string; status: string; reason?: string }[] }
}

interface Clients {
  networkingApi: Pick<NetworkingV1Api, 'listIngressForAllNamespaces'>
  coreApi: Pick<CoreV1Api, 'listServiceForAllNamespaces'> & Partial<Pick<CoreV1Api, 'listNamespacedPod'>>
  discoveryApi: Pick<DiscoveryV1Api, 'listEndpointSliceForAllNamespaces'>
  customApi?: Pick<CustomObjectsApi, 'listClusterCustomObject'>
}

type Resource = { metadata?: V1ObjectMeta }
type EndpointIndex = Map<string, { ready: number; total: number }>

function annotationsFor(resource: Resource) {
  return resource?.metadata?.annotations || {}
}

function isEnabled(resource: Resource) {
  return annotationsFor(resource)[`${annotationPrefix}enabled`] === 'true'
}

function displayMetadata(resource: Resource) {
  if (!resource.metadata?.name || !resource.metadata.namespace) throw new Error('Missing Kubernetes resource identity')
  const annotations = annotationsFor(resource)
  const credentialProfile = annotations[`${annotationPrefix}credentials`] || null
  return {
    name: annotations[`${annotationPrefix}name`] || resource.metadata.name,
    category: annotations[`${annotationPrefix}category`] || 'Applications',
    description: annotations[`${annotationPrefix}description`] || '',
    credentialProfile,
    hasCredentials: credentialProfile !== null && Object.hasOwn(credentialProfiles, credentialProfile)
      && Boolean(credentialProfiles[credentialProfile].secretName),
    namespace: resource.metadata.namespace,
    resourceName: resource.metadata.name,
  }
}

class KubernetesService {
  networkingApi: Clients['networkingApi']
  coreApi: Clients['coreApi']
  discoveryApi: Clients['discoveryApi']
  customApi?: Clients['customApi']

  constructor(clients?: Clients) {
    if (clients) {
      this.customApi = clients.customApi
      this.networkingApi = clients.networkingApi
      this.coreApi = clients.coreApi
      this.discoveryApi = clients.discoveryApi
      return
    }

    const kubeConfig = new KubeConfig()
    kubeConfig.loadFromCluster()
    this.customApi = kubeConfig.makeApiClient(CustomObjectsApi)
    this.networkingApi = kubeConfig.makeApiClient(NetworkingV1Api)
    this.coreApi = kubeConfig.makeApiClient(CoreV1Api)
    this.discoveryApi = kubeConfig.makeApiClient(DiscoveryV1Api)
  }

  async getDashboardItems() {
    const [ingressResponse, serviceResponse, endpointSliceResponse, certs, pods] = await Promise.all([
      this.networkingApi.listIngressForAllNamespaces(),
      this.coreApi.listServiceForAllNamespaces(),
      this.discoveryApi.listEndpointSliceForAllNamespaces(),
      this.customApi?.listClusterCustomObject({ group: 'cert-manager.io', version: 'v1', plural: 'certificates' }),
      this.coreApi.listNamespacedPod?.({ namespace: 'applications', labelSelector: 'localdev.app' }),
    ])

    const certificates: Certificate[] = certs?.items ?? []
    const endpointIndex = this.buildEndpointIndex(endpointSliceResponse.items)
    const ingresses = ingressResponse.items
      .filter(isEnabled)
      .map(ingress => this.ingressItem(ingress, endpointIndex))
    const services = this.deduplicateServices(
      serviceResponse.items
        .filter(isEnabled)
        .map(service => this.serviceItem(service, endpointIndex)),
    )

    const items = [...ingresses, ...services]
      .sort((left, right) => left.category.localeCompare(right.category) || left.name.localeCompare(right.name))

    for (const item of items) {
      const cert = certificates.find(c => c.metadata.namespace === item.namespace &&
        c.spec.dnsNames?.some(host => item.urls.includes('https://' + host)))
      if (cert) {
        const ready = cert.status?.conditions?.find(c => c.type === 'Ready')
        item.certificate = { expires: cert.status?.notAfter, ready: ready?.status === 'True', reason: ready?.reason }
      }
      if (item.status === 'unavailable') item.reason = 'No ready backend endpoints'
      if (item.namespace !== 'applications') continue
      const appPods = (pods?.items ?? []).filter(p => p.metadata?.labels?.['localdev.app'] === item.resourceName)
      item.logs = appPods.map(p => p.metadata?.name).filter(name => name !== undefined)
      const waiting = appPods.flatMap(p => p.status?.containerStatuses || []).find(c => c.state?.waiting)
      if (waiting) item.reason = waiting.state?.waiting?.reason
      else if (!appPods.length && item.status === 'unavailable') item.reason = 'No running application pods'
    }

    const span = trace.getActiveSpan()
    span?.setAttribute('dashboard.items.count', items.length)
    span?.setAttribute('dashboard.ingresses.count', ingresses.length)
    span?.setAttribute('dashboard.services.count', services.length)
    return items
  }

  buildEndpointIndex(endpointSlices: V1EndpointSlice[]) {
    const index: EndpointIndex = new Map()
    for (const endpointSlice of endpointSlices) {
      const namespace = endpointSlice.metadata?.namespace
      const serviceName = endpointSlice.metadata?.labels?.['kubernetes.io/service-name']
      if (!namespace || !serviceName) continue

      const key = `${namespace}/${serviceName}`
      const current = index.get(key) || { ready: 0, total: 0 }
      for (const endpoint of endpointSlice.endpoints || []) {
        current.total += 1
        if (endpoint.conditions?.ready !== false) current.ready += 1
      }
      index.set(key, current)
    }
    return index
  }

  ingressItem(ingress: V1Ingress, endpointIndex: EndpointIndex): Service {
    const metadata = displayMetadata(ingress)
    const tlsHosts = new Set((ingress.spec?.tls || []).flatMap(tls => tls.hosts || []))
    const rules = ingress.spec?.rules || []
    const urls = rules
      .map(rule => rule.host)
      .filter(host => host !== undefined)
      .map(host => `${tlsHosts.has(host) ? 'https' : 'http'}://${host}`)
    const backendServices = rules.flatMap(rule => rule.http?.paths || [])
      .map(path => path.backend?.service?.name)
      .filter(name => name !== undefined)

    return {
      ...metadata,
      id: `ingress:${metadata.namespace}/${metadata.resourceName}`,
      type: 'http',
      status: this.statusForServices(metadata.namespace, backendServices, endpointIndex),
      urls: [...new Set(urls)],
      connections: [],
    }
  }

  serviceItem(service: V1Service, endpointIndex: EndpointIndex): Service {
    const metadata = displayMetadata(service)
    const annotations = annotationsFor(service)
    const host = annotations[`${annotationPrefix}host`]
    const hostPort = Number.parseInt(annotations[`${annotationPrefix}port`], 10)
    const protocol = annotations[`${annotationPrefix}protocol`] || 'tcp'
    let connections

    if (host && Number.isInteger(hostPort)) {
      connections = [{
        label: protocol.toUpperCase(),
        endpoint: `${host}:${hostPort}`,
      }]
    }
    else {
      connections = (service.spec?.ports || []).map((port) => {
        const servicePort = Number(port.port)
        return {
          label: port.name || `${port.protocol || 'TCP'} ${servicePort}`,
          endpoint: `${metadata.resourceName}.${metadata.namespace}.svc.cluster.local:${servicePort}`,
          command: `kubectl --kubeconfig .state/${(process.env.KUBE_CONTEXT || 'kind-local-dev').replace(/^kind-/, '')}.kubeconfig --context ${process.env.KUBE_CONTEXT || 'kind-local-dev'} --namespace ${metadata.namespace} port-forward service/${metadata.resourceName} ${servicePort}:${servicePort}`,
        }
      })
    }

    return {
      ...metadata,
      id: `service:${metadata.namespace}/${metadata.resourceName}`,
      type: 'service',
      status: this.statusForServices(metadata.namespace, [metadata.resourceName], endpointIndex),
      urls: [],
      connections,
    }
  }

  statusForServices(namespace: string, serviceNames: string[], endpointIndex: EndpointIndex): Service['status'] {
    if (serviceNames.length === 0) return 'unknown'
    return serviceNames.every((serviceName) => {
      return (endpointIndex.get(`${namespace}/${serviceName}`)?.ready || 0) > 0
    }) ? 'ready' : 'unavailable'
  }

  deduplicateServices(services: Service[]) {
    const deduplicated = new Map<string, Service>()
    const preferred = [...services].sort((left, right) => {
      const leftRank = left.resourceName.endsWith('-rw') ? 0 : 1
      const rightRank = right.resourceName.endsWith('-rw') ? 0 : 1
      return leftRank - rightRank
    })

    for (const service of preferred) {
      const key = `${service.namespace}/${service.name}`
      if (!deduplicated.has(key)) {
        deduplicated.set(key, service)
      }
    }
    return [...deduplicated.values()]
  }
}

export { KubernetesService, annotationPrefix }
