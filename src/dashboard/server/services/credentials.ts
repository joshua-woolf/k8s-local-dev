import type { Credentials } from '../../api.ts'
import { CoreV1Api, KubeConfig } from '@kubernetes/client-node'
import { ErrorResponse } from '../middleware/errorHandler.ts'

const secretNamespace = 'data'

interface Profile {
  secretName?: string
  fields: ({ label: string; sensitive?: boolean } & ({ key: string } | { value: string }))[]
}

const credentialProfiles: Readonly<Record<string, Profile>> = Object.freeze({
  clickhouse: {
    secretName: 'clickhouse-credentials',
    fields: [
      { label: 'Username', key: 'username' },
      { label: 'Password', key: 'password', sensitive: true },
      { label: 'Database', value: 'app' },
    ],
  },
  grafana: {
    fields: [
      { label: 'Authentication', value: 'Anonymous Admin' },
    ],
  },
  none: {
    fields: [
      { label: 'Authentication', value: 'None' },
    ],
  },
  garage: {
    secretName: 'garage-credentials',
    fields: [
      { label: 'Access key', key: 'access' },
      { label: 'Secret key', key: 'secret', sensitive: true },
    ],
  },
  mailpit: {
    secretName: 'mailpit-credentials',
    fields: [
      { label: 'Username', key: 'username' },
      { label: 'Password', key: 'password', sensitive: true },
    ],
  },
  nats: {
    secretName: 'nats-credentials',
    fields: [
      { label: 'Username', key: 'username' },
      { label: 'Password', key: 'password', sensitive: true },
    ],
  },
  pgadmin: {
    secretName: 'pgadmin-credentials',
    fields: [
      { label: 'Email', value: 'admin@local.dev' },
      { label: 'Password', key: 'password', sensitive: true },
    ],
  },
  postgres: {
    secretName: 'postgres-app',
    fields: [
      { label: 'Username', key: 'username' },
      { label: 'Password', key: 'password', sensitive: true },
      { label: 'Database', value: 'app' },
    ],
  },
  valkey: {
    secretName: 'valkey-credentials',
    fields: [
      { label: 'Username', key: 'username' },
      { label: 'Password', key: 'password', sensitive: true },
    ],
  },
})

function decodeSecretValue(data: Record<string, string>, key: string) {
  const encoded = data[key]
  if (!encoded) throw new Error(`Credential Secret is missing the ${key} field`)
  return Buffer.from(encoded, 'base64').toString('utf8')
}

class CredentialsService {
  private coreApi: Pick<CoreV1Api, 'readNamespacedSecret'>

  constructor(coreApi?: Pick<CoreV1Api, 'readNamespacedSecret'>) {
    if (coreApi) {
      this.coreApi = coreApi
      return
    }

    const kubeConfig = new KubeConfig()
    kubeConfig.loadFromCluster()
    this.coreApi = kubeConfig.makeApiClient(CoreV1Api)
  }

  async getCredentials(profileName: string): Promise<Credentials> {
    const profile = credentialProfiles[profileName]
    if (!Object.hasOwn(credentialProfiles, profileName)) throw new ErrorResponse('Unknown credential profile', 404)

    let data: Record<string, string> = {}
    if (profile.secretName) {
      const secret = await this.coreApi.readNamespacedSecret({
        name: profile.secretName,
        namespace: secretNamespace,
      })
      data = secret.data ?? {}
    }

    return {
      profile: profileName,
      fields: profile.fields.map(field => ({
        label: field.label,
        sensitive: field.sensitive || false,
        value: 'value' in field ? field.value : decodeSecretValue(data, field.key),
      })),
    }
  }
}

export { credentialProfiles, CredentialsService, decodeSecretValue, secretNamespace }
