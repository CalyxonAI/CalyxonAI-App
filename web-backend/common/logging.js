const conf = require("../../conf.json");

function logError(err) {
  console.error(err);
  return { code: conf.errorIDs.NULL, body: "Error" };
}

module.exports = {
  logError,
};
