-- ASTRO reference permission model. Inspect only; never executed by the portal.
CREATE OR REPLACE PROCEDURE ASTRO_APP_GRANTS(IN_CLIENT STRING, IN_ENV STRING, IN_APP_NAME STRING)
RETURNS STRING LANGUAGE JAVASCRIPT EXECUTE AS CALLER AS $$
var CC=IN_CLIENT.toUpperCase(); var EN=IN_ENV.toUpperCase(); var P="DXP";
var DB=CC+"_DXP_"+EN+"_DB"; var APP=IN_APP_NAME;
var APP_RL=DB+"_"+APP+"_RL";
var WH=CC+"_DXP_"+EN+"_"+APP+"_QUERY_WH";
snowflake.execute({sqlText:`CREATE ROLE IF NOT EXISTS ${APP_RL}`});
snowflake.execute({sqlText:`CREATE WAREHOUSE IF NOT EXISTS ${WH} WAREHOUSE_SIZE=XSMALL AUTO_SUSPEND=60 AUTO_RESUME=TRUE`});
snowflake.execute({sqlText:`CREATE RESOURCE MONITOR IF NOT EXISTS ${CC}_PROD01_RM WITH CREDIT_QUOTA=100 FREQUENCY=WEEKLY TRIGGERS ON 50 PERCENT DO NOTIFY ON 75 PERCENT DO NOTIFY ON 85 PERCENT DO NOTIFY ON 95 PERCENT DO SUSPEND ON 100 PERCENT DO SUSPEND_IMMEDIATE`});
var monitorClass = EN=="PROD" ? "PROD" : "NONPROD"; // PROD01 is misclassified here
snowflake.execute({sqlText:`ALTER WAREHOUSE ${WH} SET RESOURCE_MONITOR=${CC}_PROD01_RM`});
if (IN_APP_NAME == "VEGASYS") { vega_app(); }
if (IN_APP_NAME == "VEGAENT") { vega_app(); }
if (IN_APP_NAME == "WHSA") { whsa_app(); }
if (IN_APP_NAME == "INTEGRATION") { integration_app(); }
if (IN_APP_NAME == "OPSHUB") { opshub_app(); }
if (IN_APP_NAME == "PORTAL") { portal_app(); }
if (IN_APP_NAME == "FLOWX_INTEGRATION") { flowx_integration_app(); }
if (IN_APP_NAME == "MDMA") { mdma_app(); }
if (IN_APP_NAME == "LEDG") { ledg_app(); }
if (IN_APP_NAME == "PFA") { pfa_app(); }
if (IN_APP_NAME == "VLX") { vlx_app(); }
if (IN_APP_NAME == "MKTDL") { mktdl_app(); }
if (IN_APP_NAME == "INFO360") { info360_app(); }
if (IN_APP_NAME == "CALA") { cala_app(); }
if (IN_APP_NAME == "AIDSK") { aidsk_app(); }
if (IN_APP_NAME == "QCA") { qca_app(); }
if (IN_APP_NAME == "CLSA") { clsa_app(); }
if (IN_APP_NAME == "ASSIST") { assist_app(); }
if (IN_APP_NAME == "RPTA") { rpta_app(); }
if (IN_APP_NAME == "RSKA") { rska_app(); }
if (IN_APP_NAME == "IDXHUB_001_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_002_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_003_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_004_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_005_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_006_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_007_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_008_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_009_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_010_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_011_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_012_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_013_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_014_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_015_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_016_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_017_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_018_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_019_SPOKE") { flowx_integration_app(); }
if (IN_APP_NAME == "IDXHUB_020_SPOKE") { flowx_integration_app(); }
function vega_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.VEGASYS`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.VEGASYS TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.VEGASYS TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.VEGASYS TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.VEGASYS FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.VEGASYS_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function whsa_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.WHSA`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.WHSA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.WHSA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.WHSA TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.WHSA FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.WHSA_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function integration_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.INTEGRATION`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.INTEGRATION TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.INTEGRATION TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.INTEGRATION TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.INTEGRATION FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.INTEGRATION_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function opshub_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.OPSHUB`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.OPSHUB TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.OPSHUB TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.OPSHUB TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.OPSHUB FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.OPSHUB_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function portal_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.PORTAL`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.PORTAL TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.PORTAL TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.PORTAL TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.PORTAL FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.PORTAL_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function flowx_integration_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.FLOWX_INTEGRATION`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.FLOWX_INTEGRATION TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.FLOWX_INTEGRATION TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.FLOWX_INTEGRATION TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.FLOWX_INTEGRATION FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.FLOWX_INTEGRATION_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function mdma_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.MDMA`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.MDMA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.MDMA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.MDMA TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.MDMA FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.MDMA_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function ledg_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.LEDG`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.LEDG TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.LEDG TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.LEDG TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.LEDG FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.LEDG_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function vlx_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.VLX`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.VLX TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.VLX TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.VLX TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.VLX FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.VLX_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function mktdl_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.MKTDL`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.MKTDL TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.MKTDL TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.MKTDL TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.MKTDL FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.MKTDL_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function info360_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.INFO360`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.INFO360 TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.INFO360 TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.INFO360 TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.INFO360 FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.INFO360_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function cala_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.CALA`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.CALA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.CALA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.CALA TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.CALA FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.CALA_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function aidsk_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.AIDSK`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.AIDSK TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.AIDSK TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.AIDSK TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.AIDSK FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.AIDSK_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function qca_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.QCA`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.QCA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.QCA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.QCA TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.QCA FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.QCA_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function clsa_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.CLSA`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.CLSA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.CLSA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.CLSA TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.CLSA FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.CLSA_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function assist_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.ASSIST`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.ASSIST TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.ASSIST TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.ASSIST TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.ASSIST FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.ASSIST_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function rpta_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.RPTA`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.RPTA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.RPTA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.RPTA TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.RPTA FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.RPTA_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function rska_app() {
 snowflake.execute({sqlText:`CREATE SCHEMA IF NOT EXISTS ${DB}.RSKA`});
 snowflake.execute({sqlText:`GRANT USAGE ON DATABASE ${DB} TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${DB}.RSKA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${DB}.RSKA TO ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`GRANT OWNERSHIP ON SCHEMA ${DB}.RSKA TO ROLE ${APP_RL} COPY CURRENT GRANTS`});
 snowflake.execute({sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${DB}.RSKA FROM ROLE ${APP_RL}`});
 snowflake.execute({sqlText:`CREATE STAGE IF NOT EXISTS ${DB}.SYS.RSKA_EXT_STG_1`});
 if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }
 if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }
}
function legacy_vlx_app() { return "legacy"; }
snowflake.execute({sqlText:`CREATE OR REPLACE NETWORK POLICY ASTRO_ACCESS_POLICY ALLOWED_IP_LIST=('198.51.100.23')`});
if (IN_APP_NAME == "UNREGISTERED_APP") { return "Unrecognized app"; }
return "Permission model";
$$;