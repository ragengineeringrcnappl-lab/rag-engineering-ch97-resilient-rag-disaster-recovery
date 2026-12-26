// Chapter 97 reference deployment on Azure. NOT VALIDATED: no Azure CLI or Bicep compiler was available
// when this file was written. Run `az bicep build --file main.bicep` before using it.
//
// Resources: Log Analytics + Container Apps environment; control-plane and data-plane container apps
// (images from Azure Container Registry); frontend container app; PostgreSQL Flexible Server with the
// VECTOR extension allow-listed; Azure OpenAI account with a text-embedding-3-large deployment
// (requested with dimensions=1536 by the application) and a chat deployment.
// Feature flags are plain environment variables (FF_*). Fault injection is always false here.

targetScope = 'resourceGroup'

@description('Short name used in resource names.')
param appName string = 'airline-ops-rag'

param location string = resourceGroup().location

@description('Container image for the backend (control and data planes share it).')
param backendImage string

@description('Container image for the React UI.')
param frontendImage string

@description('PostgreSQL administrator login.')
param pgAdminLogin string = 'opsadmin'

@secure()
@description('PostgreSQL administrator password. Pass from Key Vault in practice.')
param pgAdminPassword string

@secure()
@description('Identity signing secret (32+ characters). Demo identities must be disabled.')
param identitySecret string

@secure()
@description('Service-to-service secret (32+ characters).')
param serviceSecret string

@description('Azure feature flags. Set true to switch the Azure resources on.')
param ffAzureEmbeddingsEnabled bool = false
param ffAzureChatEnabled bool = false
param ffCachedProcedureFallbackEnabled bool = true
param ffRetrievalOnlyFallbackEnabled bool = true

var suffix = uniqueString(resourceGroup().id)
var pgName = '${appName}-pg-${suffix}'
var aoaiName = '${appName}-aoai-${suffix}'
var envName = '${appName}-env'

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${appName}-logs-${suffix}'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

resource cae 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: envName
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

resource pg 'Microsoft.DBforPostgreSQL/flexibleServers@2023-12-01-preview' = {
  name: pgName
  location: location
  sku: {
    name: 'Standard_B2ms'
    tier: 'Burstable'
  }
  properties: {
    version: '17'
    administratorLogin: pgAdminLogin
    administratorLoginPassword: pgAdminPassword
    storage: { storageSizeGB: 32 }
    backup: { backupRetentionDays: 14, geoRedundantBackup: 'Enabled' }
    highAvailability: { mode: 'Disabled' }
  }
}

resource pgExtensions 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2023-12-01-preview' = {
  parent: pg
  name: 'azure.extensions'
  properties: {
    value: 'VECTOR'
    source: 'user-override'
  }
}

resource pgDb 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2023-12-01-preview' = {
  parent: pg
  name: 'airline_ops'
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
}

resource aoai 'Microsoft.CognitiveServices/accounts@2024-04-01-preview' = {
  name: aoaiName
  location: location
  kind: 'OpenAI'
  sku: { name: 'S0' }
  properties: {
    customSubDomainName: aoaiName
    publicNetworkAccess: 'Enabled'
  }
}

resource embedDeploy 'Microsoft.CognitiveServices/accounts/deployments@2024-04-01-preview' = {
  parent: aoai
  name: 'text-embedding-3-large'
  sku: { name: 'Standard', capacity: 30 }
  properties: {
    model: { format: 'OpenAI', name: 'text-embedding-3-large', version: '1' }
  }
}

resource chatDeploy 'Microsoft.CognitiveServices/accounts/deployments@2024-04-01-preview' = {
  parent: aoai
  name: 'gpt-4o-mini'
  sku: { name: 'Standard', capacity: 30 }
  properties: {
    model: { format: 'OpenAI', name: 'gpt-4o-mini', version: '2024-07-18' }
  }
  dependsOn: [ embedDeploy ]
}

var commonEnv = [
  { name: 'ENVIRONMENT', value: 'production' }
  { name: 'DATABASE_URL', value: 'postgresql://${pgAdminLogin}:${pgAdminPassword}@${pg.properties.fullyQualifiedDomainName}:5432/airline_ops?sslmode=require' }
  { name: 'IDENTITY_SECRET', value: identitySecret }
  { name: 'SERVICE_SECRET', value: serviceSecret }
  { name: 'DEMO_IDENTITY_ENABLED', value: 'false' }
  { name: 'FAULT_INJECTION_ENABLED', value: 'false' }
  { name: 'FF_AZURE_EMBEDDINGS_ENABLED', value: string(ffAzureEmbeddingsEnabled) }
  { name: 'FF_AZURE_CHAT_ENABLED', value: string(ffAzureChatEnabled) }
  { name: 'FF_CACHED_PROCEDURE_FALLBACK_ENABLED', value: string(ffCachedProcedureFallbackEnabled) }
  { name: 'FF_RETRIEVAL_ONLY_FALLBACK_ENABLED', value: string(ffRetrievalOnlyFallbackEnabled) }
  { name: 'EMBEDDING_MODEL_ID', value: 'text-embedding-3-large' }
  { name: 'EMBEDDING_DIMENSIONS', value: '1536' }
  { name: 'AZURE_OPENAI_ENDPOINT', value: aoai.properties.endpoint }
  { name: 'AZURE_OPENAI_API_KEY', value: aoai.listKeys().key1 }
  { name: 'AZURE_EMBEDDING_DEPLOYMENT', value: 'text-embedding-3-large' }
  { name: 'AZURE_CHAT_DEPLOYMENT', value: 'gpt-4o-mini' }
  { name: 'BACKUP_DIR', value: '/app/backups' }
]

resource controlApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: '${appName}-control'
  location: location
  properties: {
    managedEnvironmentId: cae.id
    configuration: {
      ingress: { external: true, targetPort: 8001 }
    }
    template: {
      containers: [
        {
          name: 'control-plane'
          image: backendImage
          command: [ 'uvicorn', 'app.control_plane.api:app', '--host', '0.0.0.0', '--port', '8001' ]
          env: concat(commonEnv, [ { name: 'SERVICE_NAME', value: 'control-plane' } ])
          resources: { cpu: json('0.5'), memory: '1Gi' }
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 3 }
    }
  }
}

resource dataApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: '${appName}-data'
  location: location
  properties: {
    managedEnvironmentId: cae.id
    configuration: {
      ingress: { external: false, targetPort: 8000 }
    }
    template: {
      containers: [
        {
          name: 'data-plane'
          image: backendImage
          command: [ 'uvicorn', 'app.data_plane.api:app', '--host', '0.0.0.0', '--port', '8000' ]
          env: concat(commonEnv, [
            { name: 'SERVICE_NAME', value: 'data-plane' }
            { name: 'CONTROL_PLANE_URL', value: 'https://${controlApp.properties.configuration.ingress.fqdn}' }
          ])
          resources: { cpu: json('1.0'), memory: '2Gi' }
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 5 }
    }
  }
}

resource frontendApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: '${appName}-ui'
  location: location
  properties: {
    managedEnvironmentId: cae.id
    configuration: {
      ingress: { external: true, targetPort: 80 }
    }
    template: {
      containers: [
        {
          name: 'frontend'
          image: frontendImage
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 2 }
    }
  }
}

output controlUrl string = 'https://${controlApp.properties.configuration.ingress.fqdn}'
output uiUrl string = 'https://${frontendApp.properties.configuration.ingress.fqdn}'
output postgresHost string = pg.properties.fullyQualifiedDomainName
