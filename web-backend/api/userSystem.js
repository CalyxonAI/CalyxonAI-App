common = require("../common/common.js");
jwt = require("jsonwebtoken");

async function sendAuthOTPtoUser(reqBody, auth0Domain, auth0ClientID, reqID) {
  const { email } = reqBody;

  try {
    if (!common.validateValue("email", email)) {
      return common.validateValue("email", email);
    }

    const response = await fetch(`https://${auth0Domain}/passwordless/start`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        client_id: auth0ClientID,
        connection: "email",
        email,
        send: "code",
      }),
    });
    const data = await response.json();

    if (!response.ok) {
      // let returnError = common.logError(data);
      // return {
      //   status: returnError.status,
      //   body: {
      //     success: false,
      //     body: { errorCode: returnError.code, error: returnError.body },
      //   },
      // };
      return common.handleError(data);
    }

    return {
      status: 200,
      body: { success: true, body: {} },
    };
  } catch (err) {
    // let returnError = common.logError(err);
    // return {
    //   status: returnError.status,
    //   body: {
    //     success: false,
    //     body: { errorCode: returnError.code, error: returnError.body },
    //   },
    // };
    return common.handleError(err);
  }
}

async function verifyAuthOTPbyUser(
  reqBody,
  auth0Domain,
  auth0ClientID,
  auth0ClientSecret,
  reqID
) {
  const { email, otp } = reqBody;

  try {
    if (!common.validateValue("email", email)) {
      return common.validateValue("email", email);
    }

    const tokenRes = await fetch(`https://${auth0Domain}/oauth/token`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        grant_type: "http://auth0.com/oauth/grant-type/passwordless/otp",
        client_id: auth0ClientID,
        client_secret: auth0ClientSecret,
        username: email,
        otp,
        realm: "email",
        scope: "openid email profile",
      }),
    });
    const data = await tokenRes.json();

    if (!tokenRes.ok) {
      // let returnError = common.logError(data);
      // return {
      //   status: returnError.status,
      //   body: {
      //     success: false,
      //     body: { errorCode: returnError.code, error: returnError.body },
      //   },
      // };
      return common.handleError(data);
    }

    const { id_token } = data;

    return {
      status: 200,
      body: { success: true, body: { id: id_token } },
      cookies: [
        {
          name: "userIDToken",
          value: id_token,
          options: {
            httpOnly: true,
            secure: true,
            sameSite: "none",
            maxAge: 600 * 1000,
          },
        },
      ],
    };
  } catch (err) {
    //   let returnError = common.logError(err);
    //   return {
    //     status: returnError.status,
    //     body: {
    //       success: false,
    //       body: { errorCode: returnError.code, error: returnError.body },
    //     },
    //   };
    return common.handleError(err);
  }
}

async function signup(
  reqBody,
  userIDToken,
  pgPool,
  usersTableName,
  sessionSecret,
  reqId
) {
  const { name, email, company, website, opportunities } = reqBody;

  if (!common.validateValue("email", email)) {
    return common.validateValue("email", email);
  }

  let decoded;
  try {
    decoded = jwt.verify(userIDToken, sessionSecret);
  } catch (err) {
    return common.handleError(err);
  }
  const auth0Id = decoded.sub;

  let user = await common.runQuery(
    pgPool,
    `SELECT * FROM ${usersTableName} WHERE auth0_id = $1`,
    [auth0Id]
  );

  if (!common.validateValue("accountnotexists", user.rows.length)) {
    return common.validateValue("accountnotexists", user.rows.length);
  }

  await common.addRowToTable(pgPool, usersTableName, undefined, [
    auth0Id,
    email.toLowerCase(),
    name,
    company,
    website,
    opportunities,
  ]);

  response = await login(
    reqBody,
    userIDToken,
    pgPool,
    usersTableName,
    sessionSecret,
    reqID
  );

  return response;
}

async function login(
  reqBody,
  userIDToken,
  pgPool,
  usersTableName,
  sessionSecret,
  reqID
) {
  const { email } = reqBody;

  if (!common.validateValue("email", email)) {
    return common.validateValue("email", email);
  }

  let decoded;
  try {
    decoded = jwt.verify(userIDToken, sessionSecret);
  } catch (err) {
    return common.handleError(err);
  }
  const auth0ID = decoded.sub;

  let user = await common.runQuery(
    pgPool,
    `SELECT * FROM ${usersTableName} WHERE auth0_id = $1`,
    [auth0ID]
  );
  if (!common.validateValue("accountexists", user.rows.length)) {
    return common.validateValue("accountexists", user.rows.length);
  }

  const sessionToken = createSession(user[0].id, auth0ID, sessionSecret);

  return {
    status: 200,
    body: { success: true, body: { ok: true } },
    cookies: [
      {
        name: "session",
        value: sessionToken,
        options: { httpOnly: true, secure: true, sameSite: "none" },
      },
    ],
  };
}

function createSession(userID, auth0ID, sessionSecret) {
  return jwt.sign(
    {
      uid: userID,
      auth0_id: auth0ID,
    },
    sessionSecret,
    { expiresIn: "7d" }
  );
}

module.exports = {
  signup,
  login,
  sendAuthOTPtoUser,
  verifyAuthOTPbyUser,
};
