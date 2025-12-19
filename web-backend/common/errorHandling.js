const conf = require("../../conf.json");
const common = require("./common");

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
  common.handleError(err);
  return jsonErrorRes(500, conf.errorIDs.NULL, "Error");
}

module.exports = {
  handleError,
};
