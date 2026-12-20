export interface Service {
  id: string
  name: string
  type: 'http' | 'service'
  category: string
  description: string
  namespace: string
  resourceName: string
  status: 'ready' | 'unavailable' | 'unknown'
  reason?: string
  certificate?: { ready: boolean; expires?: string; reason?: string }
  logs?: string[]
  urls: string[]
  connections: { label: string; endpoint: string; command?: string }[]
  credentialProfile: string | null
  hasCredentials: boolean
}

export interface Credentials {
  profile: string
  fields: { label: string; value: string; sensitive: boolean }[]
}

export interface Overview {
  context?: string
  metrics: Partial<Record<'cpu' | 'memory' | 'storage', number>>
}
