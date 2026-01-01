const conf = require("../../conf.json");
const logging = require("./logging");

function jsonErrorRes(status, code, body, reqID) {
  return {
    status: status,
    body: {
      success: false,
      body: { errorCode: code, error: body, requestID: reqID },
    },
  };
}

function handleError(errType, err, reqID = undefined) {
  errType = (errType || "internal").toLowerCase();

  let errorStatus = 500;
  let errorID = conf.errorIDs.NULL;
  let errorMsg = "ERROR [UNIDENTIFIED]";
  let error = err; // full error for logs only

  /* =========================
     AUTH0 ERRORS
     ========================= */
  if (errType === "auth0") {
    errorID = conf.errorIDs.AUTH.AUTH0_ERR;
    errorMsg = "Authentication service error";

    if (typeof err === "object" && err.error) {
      // if (err.error === "invalid_client") {
      //   errorID = conf.errorIDs.INTERNALERR;
      //   errorMsg = "Server configuration error";
      // }

      // if (err.error === "access_denied") {
      //   errorStatus = 401;
      //   errorID = conf.errorIDs.NOT_AUTHENTICATED;
      //   errorMsg = "Invalid credentials";
      // }

      if (err.error === "too_many_attempts") {
        errorStatus = 429;
        errorID = conf.errorIDs.AUTH.RATE_LIMITED;
        errorMsg = "Too many attempts. Try again later.";
      }

      if (err.error === "invalid_grant") {
        errorStatus = 429;
        errorID = conf.errorIDs.AUTH.INVALID_OTP;
        errorMsg = "Invalid or Expired Code.";
      }
    }
  }

  /* =========================
     AUTH ERRORS
     ========================= */
  if (errType === "auth") {
    errorID = conf.errorIDs.AUTH.NULL;
    errorMsg = "Authentication error";

    if (err === "account_not_found") {
      errorStatus = 400;
      errorID = conf.errorIDs.AUTH.ACCOUNT_NOT_FOUND;
      errorMsg = "Account does not exist";
    }

    if (err === "account_already_exists") {
      errorStatus = 400;
      errorID = conf.errorIDs.AUTH.ACCOUNT_ALREADY_EXISTS;
      errorMsg = "Account already exists";
    }

    if (err === "not_authenticated") {
      errorStatus = 401;
      errorID = conf.errorIDs.AUTH.NOT_AUTHENTICATED;
      errorMsg = "Not authenticated";
    }
  }

  /* =========================
     VALIDATION ERRORS
     ========================= */
  // if (errType === "validation") {
  //   errorStatus = 400;
  //   errorID = conf.errorIDs.VALIDATIONERR;
  //   errorMsg = typeof err === "string" ? err : "Invalid input provided";
  // }

  /* =========================
     DATABASE ERRORS
     ========================= */
  // if (errType === "database") {
  //   errorID = conf.errorIDs.DATABASEERR;
  //   errorMsg = "Server error";

  //   if (typeof err === "object" && err.code) {
  //     if (err.code === "23505") {
  //       errorStatus = 409;
  //       errorID = conf.errorIDs.DUPLICATE_ENTRY;
  //       errorMsg = "Record already exists";
  //     }

  //     if (err.code === "28P01") {
  //       errorID = conf.errorIDs.INTERNALERR;
  //       errorMsg = "Server configuration error";
  //     }
  //   }
  // }

  /* =========================
     INTERNAL / SYSTEM ERRORS
     ========================= */
  // if (errType === "internal" || errType === "system") {
  //   errorID = conf.errorIDs.INTERNALERR;
  //   errorMsg = "Internal server error";
  // }

  /* =========================
     FINAL LOGGING
     ========================= */
  logging.logError(err);

  return jsonErrorRes(errorStatus, errorID, errorMsg, reqID);
}

module.exports = {
  handleError,
};
