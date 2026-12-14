// Microsoft Copilot Insights: every Azure resource, in one resource group.
//
// Private by default:
// - PostgreSQL has no public endpoint. It sits in a delegated subnet, and the
//   Container Apps environment reaches it over the virtual network.
// - Secrets live in Key Vault (RBAC only). The container apps read them with a
//   user-assigned managed identity.
// - Generated secrets combine two GUIDs (about 244 random bits). The installer
//   supplies its own cryptographically random values instead.
//
// Used two ways:
// - The client installer (CopilotInsights.cmd -> Azure). imageRegistry is '',
//   meaning the private registry created here. The first pass runs with
//   deployApps=false, the installer pushes the images, then a second pass runs
//   with deployApps=true.
// - azd (main.bicep), which uses placeholder images; `azd deploy` then sets the
//   real ones.
targetScope = 'resourceGroup'

@description('Location for all resources.')
param location string = resourceGroup().location

@minLength(2)
@maxLength(12)
@description('Short lowercase prefix used to name every resource.')
param namePrefix string = 'cowork'

@minLength(3)
@description('Stable token used to name resources uniquely.')
param resourceToken string = toLower(uniqueString(resourceGroup().id, namePrefix))

@description('Tags applied to every resource.')
param tags object = {}

@description('Username of the first (break-glass) administrator.')
param adminUsername string = 'admin'

@secure()
@description('Password of the first administrator. Used once, when no accounts exist.')
param adminPassword string

@secure()
@description('PostgreSQL administrator password. Generated if not supplied.')
param postgresAdminPassword string = '${toUpper(newGuid())}-${newGuid()}'

@secure()
@description('Key that encrypts the client secret and Azure OpenAI key in the database. Generated if not supplied.')
param fernetKey string = '${newGuid()}${newGuid()}'

@secure()
@description('Key that signs sign-in sessions. Generated if not supplied.')
param secretKey string = '${newGuid()}${newGuid()}'

@description('Registry and repository the images come from. Empty means the private registry created here.')
param imageRegistry string = ''

@description('Image tag to deploy.')
param imageTag string = 'latest'

@description('Create the container apps. The installer sets this to false on its first pass, before the images are in the registry.')
param deployApps bool = true

@description('Start the apps on a placeholder image (azd replaces it).')
param usePlaceholderImages bool = false

@description('Optional public IP ranges (CIDR) allowed to open the dashboard. Empty allows any address.')
param allowedIpRanges array = []

@description('Optional full names for each resource, for organisations with a naming standard. Blank keeps the generated name. Keys: logAnalytics, identity, vnet, postgres, keyVault (3-24 chars), registry (5-50 letters and digits), environment, api, worker.')
param resourceNames object = {}

@description('Virtual network address space. Must contain both subnets.')
param vnetAddressPrefix string = '10.40.0.0/16'

@description('Subnet for the Container Apps environment (workload profiles): /27 or larger.')
param appsSubnetPrefix string = '10.40.0.0/23'

@description('Subnet for the PostgreSQL flexible server: /28 or larger.')
param databaseSubnetPrefix string = '10.40.2.0/24'

var workload = toLower(namePrefix)
var names = {
  logAnalytics: empty(resourceNames.?logAnalytics ?? '') ? '${workload}-log-${resourceToken}' : resourceNames.logAnalytics
  identity: empty(resourceNames.?identity ?? '') ? '${workload}-id-${resourceToken}' : resourceNames.identity
  vnet: empty(resourceNames.?vnet ?? '') ? '${workload}-vnet-${resourceToken}' : resourceNames.vnet
  postgres: empty(resourceNames.?postgres ?? '') ? '${workload}-psql-${resourceToken}' : resourceNames.postgres
  environment: empty(resourceNames.?environment ?? '') ? '${workload}-cae-${resourceToken}' : resourceNames.environment
  api: empty(resourceNames.?api ?? '') ? '${workload}-api-${resourceToken}' : resourceNames.api
  worker: empty(resourceNames.?worker ?? '') ? '${workload}-worker-${resourceToken}' : resourceNames.worker
  keyVault: empty(resourceNames.?keyVault ?? '') ? take('${workload}-kv-${resourceToken}', 24) : resourceNames.keyVault
  registry: empty(resourceNames.?registry ?? '') ? take('${replace(workload, '-', '')}acr${resourceToken}', 50) : resourceNames.registry
}
var useOwnRegistry = empty(imageRegistry)
var pgAdminLogin = 'coworkadmin'
var pgDatabaseName = 'copilotinsights'
var pgServerName = names.postgres
var registryName = names.registry
var registryServer = '${registryName}${environment().suffixes.acrLoginServer}'
var imageBase = useOwnRegistry ? '${registryServer}/copilot-insights' : imageRegistry
var placeholderImage = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'
var apiImage = usePlaceholderImages ? placeholderImage : '${imageBase}/api:${imageTag}'
var workerImage = usePlaceholderImages ? placeholderImage : '${imageBase}/worker:${imageTag}'

// --- Observability ------------------------------------------------------
resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: names.logAnalytics
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

// --- Identity -------------------------------------------------------------
resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: names.identity
  location: location
  tags: tags
}

// --- Network --------------------------------------------------------------
resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: names.vnet
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: [vnetAddressPrefix] }
    subnets: [
      {
        name: 'apps'
        properties: {
          addressPrefix: appsSubnetPrefix
          delegations: [{ name: 'apps', properties: { serviceName: 'Microsoft.App/environments' } }]
        }
      }
      {
        name: 'database'
        properties: {
          addressPrefix: databaseSubnetPrefix
          delegations: [{ name: 'database', properties: { serviceName: 'Microsoft.DBforPostgreSQL/flexibleServers' } }]
        }
      }
    ]
  }
}

resource pgDns 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: '${pgServerName}.private.postgres.database.azure.com'
  location: 'global'
  tags: tags
}

resource pgDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = {
  parent: pgDns
  name: 'vnet'
  location: 'global'
  properties: {
    registrationEnabled: false
    virtualNetwork: { id: vnet.id }
  }
}

// --- Database (private access only) --------------------------------------
resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: pgServerName
  location: location
  tags: tags
  sku: {
    name: 'Standard_B1ms'
    tier: 'Burstable'
  }
  properties: {
    version: '16'
    administratorLogin: pgAdminLogin
    administratorLoginPassword: postgresAdminPassword
    storage: { storageSizeGB: 32 }
    backup: { backupRetentionDays: 14, geoRedundantBackup: 'Disabled' }
    highAvailability: { mode: 'Disabled' }
    network: {
      delegatedSubnetResourceId: resourceId('Microsoft.Network/virtualNetworks/subnets', vnet.name, 'database')
      privateDnsZoneArmResourceId: pgDns.id
      publicNetworkAccess: 'Disabled'
    }
  }
  dependsOn: [pgDnsLink]

  resource database 'databases@2024-08-01' = {
    name: pgDatabaseName
  }
}

// --- Secrets (Key Vault, RBAC only) ----------------------------------------
var vaultName = names.keyVault
var secretNames = ['database-url', 'fernet-key', 'secret-key', 'admin-password']

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: vaultName
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
  }
}

resource secretDatabaseUrl 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: vault
  name: 'database-url'
  properties: {
    value: 'postgresql+psycopg://${pgAdminLogin}:${postgresAdminPassword}@${postgres.properties.fullyQualifiedDomainName}:5432/${pgDatabaseName}?sslmode=require'
  }
}

resource secretFernet 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: vault
  name: 'fernet-key'
  properties: { value: fernetKey }
}

resource secretSigning 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: vault
  name: 'secret-key'
  properties: { value: secretKey }
}

resource secretAdmin 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: vault
  name: 'admin-password'
  properties: { value: adminPassword }
}

// Key Vault Secrets User: read secret values, nothing else.
var kvSecretsUserRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '4633458b-17de-408a-b874-0445c86b69e6'
)
resource vaultReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vault.id, identity.id, kvSecretsUserRoleId)
  scope: vault
  properties: {
    roleDefinitionId: kvSecretsUserRoleId
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// --- Private image registry (installer and azd) -----------------------------
resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = if (useOwnRegistry) {
  name: registryName
  location: location
  tags: tags
  sku: { name: 'Basic' }
  properties: {
    adminUserEnabled: false
  }
}

var acrPullRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '7f951dda-4ed3-4680-a7ca-43fe172d538d'
)
resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (useOwnRegistry) {
  name: guid(resourceGroup().id, registryName, identity.id, acrPullRoleId)
  scope: registry
  properties: {
    roleDefinitionId: acrPullRoleId
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// --- Container Apps environment (in the virtual network) -------------------
resource containerEnv 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: names.environment
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
    vnetConfiguration: {
      infrastructureSubnetId: resourceId('Microsoft.Network/virtualNetworks/subnets', vnet.name, 'apps')
      internal: false
    }
    workloadProfiles: [{ name: 'Consumption', workloadProfileType: 'Consumption' }]
  }
}

var appSecrets = [
  for name in secretNames: {
    name: name
    keyVaultUrl: 'https://${vaultName}${environment().suffixes.keyvaultDns}/secrets/${name}'
    identity: identity.id
  }
]

var sharedEnv = [
  { name: 'DATABASE_URL', secretRef: 'database-url' }
  { name: 'FERNET_KEY', secretRef: 'fernet-key' }
  { name: 'SECRET_KEY', secretRef: 'secret-key' }
  { name: 'ADMIN_USERNAME', value: adminUsername }
  { name: 'ADMIN_PASSWORD', secretRef: 'admin-password' }
  { name: 'APP_ENV', value: 'production' }
]

var registries = useOwnRegistry ? [{ server: registryServer, identity: identity.id }] : []

// The dashboard's public address, which is also the dashboardUrl output. Set
// explicitly so the Entra sign-in redirect URI is always https: Container Apps
// ingress does not pass X-Forwarded-Host, so the app cannot reliably infer it.
// An operator who adds a custom domain changes this to that domain.
var apiPublicUrl = 'https://${names.api}.${containerEnv.properties.defaultDomain}'

// --- API (dashboard) container app ------------------------------------------
resource api 'Microsoft.App/containerApps@2024-03-01' = if (deployApps) {
  name: names.api
  location: location
  tags: union(tags, { 'azd-service-name': 'api' })
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    managedEnvironmentId: containerEnv.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
        ipSecurityRestrictions: [
          for (cidr, i) in allowedIpRanges: {
            name: 'allowed-${i}'
            ipAddressRange: cidr
            action: 'Allow'
          }
        ]
      }
      registries: registries
      secrets: appSecrets
    }
    template: {
      containers: [
        {
          name: 'api'
          image: apiImage
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat(sharedEnv, [
            { name: 'RUN_MIGRATIONS_ON_STARTUP', value: 'true' }
            { name: 'PUBLIC_BASE_URL', value: apiPublicUrl }
          ])
          probes: usePlaceholderImages
            ? []
            : [
                {
                  type: 'Startup'
                  httpGet: { path: '/health', port: 8000 }
                  initialDelaySeconds: 5
                  periodSeconds: 10
                  failureThreshold: 30
                }
                {
                  type: 'Liveness'
                  httpGet: { path: '/health', port: 8000 }
                  periodSeconds: 30
                  failureThreshold: 5
                }
              ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 3 }
    }
  }
  dependsOn: [vaultReader, secretDatabaseUrl, secretFernet, secretSigning, secretAdmin, acrPull, postgres::database]
}

// --- Worker container app (no ingress) ---------------------------------------
resource worker 'Microsoft.App/containerApps@2024-03-01' = if (deployApps) {
  name: names.worker
  location: location
  tags: union(tags, { 'azd-service-name': 'worker' })
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    managedEnvironmentId: containerEnv.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      registries: registries
      secrets: appSecrets
    }
    template: {
      containers: [
        {
          name: 'worker'
          image: workerImage
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat(sharedEnv, [{ name: 'RUN_MIGRATIONS_ON_STARTUP', value: 'false' }])
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
  dependsOn: [vaultReader, secretDatabaseUrl, secretFernet, secretSigning, secretAdmin, acrPull, api]
}

output registryLoginServer string = useOwnRegistry ? registryServer : ''
output registryName string = useOwnRegistry ? registryName : ''
output keyVaultName string = vault.name
output apiAppName string = names.api
output workerAppName string = names.worker
output dashboardUrl string = deployApps ? 'https://${api!.properties.configuration.ingress.fqdn}' : ''
