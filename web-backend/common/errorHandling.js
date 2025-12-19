const conf = require("../../conf.json");
const logging = require("./logging");

function jsonErrorRes(status, code, body) {
  return {
    status: status,
    body: {
      success: false,
      body: { errorCode: code, error: body },
    },
  };
}

function handleError(err) {
  logging.logError(err);
  return jsonErrorRes(500, conf.errorIDs.NULL, "Error");
}

module.exports = {
  handleError,
};
