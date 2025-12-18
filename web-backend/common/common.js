const database = require("./database");
const logging = require("./logging");
const other = require("./other");

module.exports = {
  createPSQLPool: database.createPSQLPool,
  createApp: other.createApp,
  loadConfig: other.loadConf,
  logError: logging.logError,
};
