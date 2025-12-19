common = require("../common/common.js");
jwt = require("jsonwebtoken");

async function sendAuthOTPtoUser(reqBody, auth0Domain, auth0ClientID, reqID) {
  const { email } = reqBody;

  try {
    let validationError = common.validateValue("email", email);
    if (validationError) return validationError;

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
      return common.handleError(data);
    }

    return {
      status: 200,
      body: { success: true, body: { sendOTP: true } },
    };
  } catch (err) {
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
    let validationError = common.validateValue("email", email);
    if (validationError) return validationError;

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
      return common.handleError(data);
    }

    const { id_token } = data;

    return {
      status: 200,
      body: { success: true, body: { verifiedOTP: true } },
      cookies: [
        {
          name: "userIDToken",
          value: id_token,
          options: {
            httpOnly: true,
            secure: true,
            sameSite: "lax",
            maxAge: 600 * 1000,
          },
        },
      ],
    };
  } catch (err) {
    return common.handleError(err);
  }
}

async function signup(
  reqBody,
  userIDToken,
  pgPool,
  usersTableName,
  sessionSecret,
  reqID
) {
  const { name, email, company, website, opportunities } = reqBody;

  let validationError = common.validateValue("email", email);
  if (validationError) return validationError;

  const decoded = jwt.decode(userIDToken);
  const auth0ID = decoded.sub;

  let user = await common.runQuery(
    pgPool,
    `SELECT * FROM ${usersTableName} WHERE auth0_id = $1`,
    [auth0ID]
  );

  const validationError = common.validateValue("accountnotexists", user.length);
  if (validationError) return validationError;

  await common.addRowToTable(
    pgPool,
    usersTableName,
    [
      "auth0_id",
      "email",
      "name",
      "company_name",
      "website_url",
      "opportunities",
    ],
    [auth0ID, email.toLowerCase(), name, company, website, opportunities]
  );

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

  let validationError = common.validateValue("email", email);
  if (validationError) return validationError;

  const decoded = jwt.decode(userIDToken);
  const auth0ID = decoded.sub;

  let user = await common.runQuery(
    pgPool,
    `SELECT * FROM ${usersTableName} WHERE auth0_id = $1`,
    [auth0ID]
  );
  validationError = common.validateValue("accountexists", user.length);
  if (validationError) return validationError;

  const sessionToken = createSession(user[0].id, auth0ID, sessionSecret);

  return {
    status: 200,
    body: { success: true, body: { loggedIn: true } },
    cookies: [
      {
        name: "session",
        value: sessionToken,
        options: { httpOnly: true, secure: true, sameSite: "lax" },
      },
      {
        name: "userIDToken",
        value: "",
        options: {
          httpOnly: true,
          secure: true,
          sameSite: "lax",
          maxAge: 0,
        },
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

function logout() {
  return {
    status: 200,
    body: { success: true, body: { loggedOut: true } },
    cookies: [
      {
        name: "session",
        value: "",
        options: {
          httpOnly: true,
          secure: true,
          sameSite: "lax",
          maxAge: 0,
        },
      },
    ],
  };
}

async function getUser(session, sessionSecret, pgPool, usersTableName, reqID) {
  let decoded;

  const validationError = common.validateValue("session", token);
  if (validationError) return validationError;

  try {
    decoded = jwt.verify(session, sessionSecret);
  } catch (err) {
    return common.handleError(err);
  }
  const auth0ID = decoded.auth0_id;

  let user = await common.runQuery(
    pgPool,
    `SELECT * FROM ${usersTableName} WHERE auth0_id = $1`,
    [auth0ID]
  );
  console.log(auth0ID, decoded, session, user);
  if (common.validateValue("accountexists", user.length) != true) {
    return common.validateValue("accountexists", user.length);
  }

  return {
    status: 200,
    body: {
      success: true,
      body: {
        email: user[0].email,
        name: user[0].name,
        company: user[0].company_name,
        website: user[0].website_url,
        opportunities: user[0].opportunities,
      },
    },
  };
}

module.exports = {
  signup,
  login,
  logout,
  getUser,
  sendAuthOTPtoUser,
  verifyAuthOTPbyUser,
};
