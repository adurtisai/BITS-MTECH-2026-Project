ACCOUNTS = [('snwflk1',3.0,1150,40,1900),('snwflk2',2.9,520,30,1400),('snwflk3',3.1,140,22,650)]
TENANTS = [f'T{i:03d}' for i in range(1,8)]
APPS = ['VEGASYS','VEGAENT','WHSA','INTEGRATION','OPSHUB','PORTAL','FLOWX_INTEGRATION','MDMA','LEDG','PFA','VLX','MKTDL','INFO360','CALA','AIDSK','QCA','CLSA','ASSIST','RPTA','RSKA']
SERVICES = ['WAREHOUSE_METERING','SERVERLESS_TASK','PIPE','AUTO_CLUSTERING','REPLICATION','AI_SERVICES','CLOUD_SERVICES','SEARCH_OPTIMIZATION','MATERIALIZED_VIEW','QUERY_ACCELERATION','SNOWPARK_CONTAINER_SERVICES']
AUTH_HINTS = {'390100':'Verify the username and password.','390102':'Inspect repeated failures and unlock the user after resolving the cause.',
 '390144':'Check the key fingerprint and client clock.','390156':'Review authentication policy and client settings.',
 '390190':'Check IdP certificate and SAML audience.','390303':'Check OAuth issuer, audience and signing key.',
 '390318':'Refresh the OAuth access token.','390422':'Check allowed client IPs in network policy.',
 '394304':'Update the registered public key.','394300':'Use an authenticator allowed by the authentication policy.'}

def warehouse(tenant, env, app): return f'{tenant}_DXP_{env}_{app}_QUERY_WH'
