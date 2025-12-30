const database = require("./database");
const logging = require("./logging");
const errorHandling = require("./errorHandling");
const other = require("./other");

module.exports = {
  handleError: errorHandling.handleError,
  createPSQLPool: database.createPSQLPool,
  runQuery: database.runQuery,
  addRowToTable: database.addRowToTable,
  createApp: other.createApp,
  loadConf: other.loadConf,
  apiFunc: other.apiFunc,
  validateValue: other.validateValue,
};
