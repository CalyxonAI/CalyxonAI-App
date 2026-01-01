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
      return common.handleError("auth0", data);
    }

    return {
      status: 200,
      body: { success: true, body: { sendOTP: true } },
    };
  } catch (err) {
    return common.handleError("internal", err);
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
      return common.handleError("auth0", data);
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
    return common.handleError("internal", err);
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

  validationError = common.validateValue("accountnotexists", user.length);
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

  const sessionToken = createSession(user[0].email, auth0ID, sessionSecret);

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
  // let decoded;

  // let validationError = common.validateValue("session", session);
  // if (validationError) return validationError;

  // try {
  //   decoded = jwt.verify(session, sessionSecret);
  // } catch (err) {
  //   return common.handleError("internal", err);
  // }
  // const auth0ID = decoded.auth0_id;

  // let user = await common.runQuery(
  //   pgPool,
  //   `SELECT * FROM ${usersTableName} WHERE auth0_id = $1`,
  //   [auth0ID]
  // );
  // validationError = common.validateValue("accountexists", user.length);
  // if (validationError) return validationError;

  const isAuthenticated = await authenticated(
    session,
    sessionSecret,
    pgPool,
    usersTableName
  );
  if (!isAuthenticated) {
    return common.handleError("auth", "NOT_AUTHENTICATED");
  }
  let user = isAuthenticated;

  return {
    status: 200,
    body: {
      success: true,
      body: {
        email: user.email,
        name: user.name,
        company: user.company_name,
        website: user.website_url,
        opportunities: user.opportunities,
      },
    },
  };
}

async function editUser(
  reqBody,
  session,
  sessionSecret,
  pgPool,
  usersTableName,
  reqID
) {
  const { name, email, company, website, opportunities } = reqBody;

  const isAuthenticated = await authenticated(
    session,
    sessionSecret,
    pgPool,
    usersTableName
  );
  if (!isAuthenticated) {
    return common.handleError("auth", "NOT_AUTHENTICATED");
  }

  try {
    let user = await common.runQuery(
      pgPool,
      `UPDATE ${usersTableName} SET name = $1, email = $2, company_name = $3, website_url = $4, opportunities = $5 WHERE auth0_id = $6 RETURNING *`,
      [
        name,
        email,
        company,
        website,
        opportunities,
        isAuthenticated[1].auth0_id,
      ]
    );
  } catch (err) {
    return common.handleError("database", err);
  }

  return {
    status: 200,
    body: { success: true, body: { updated: true } },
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

async function authenticated(
  sessionToken,
  sessionSecret,
  pgPool,
  usersTableName
) {
  if (!sessionToken) return false;

  try {
    const decoded = jwt.verify(sessionToken, sessionSecret);
    const { auth0_id, exp } = decoded;

    if (Date.now() >= exp * 1000) return false;

    let user = await common.runQuery(
      pgPool,
      `SELECT * FROM ${usersTableName} WHERE auth0_id = $1`,
      [auth0_id]
    );
    validationError = common.validateValue("accountexists", user.length);
    if (validationError) return false;

    return user[0];
  } catch (err) {
    return false;
  }
}
// function requireSession(sessionSecret) {
//   return (req, res, next) => {
//     const sessionToken = req.cookies.session;

//     if (!sessionToken) {
//       return res
//         .status(401)
//         .json(
//           errorHandling.jsonErrorRes(401, "NOT_AUTHENTICATED", "Login required")
//             .body
//         );
//     }

//     try {
//       const decoded = jwt.verify(sessionToken, sessionSecret);

//       // attach to request for downstream handlers
//       req.session = {
//         userId: decoded.uid,
//         auth0Id: decoded.auth0_id,
//         iat: decoded.iat,
//         exp: decoded.exp,
//       };

//       next();
//     } catch (err) {
//       return res
//         .status(401)
//         .json(
//           errorHandling.jsonErrorRes(
//             401,
//             "INVALID_SESSION",
//             "Session expired or invalid"
//           ).body
//         );
//     }
//   };
// }

module.exports = {
  signup,
  login,
  logout,
  getUser,
  editUser,
  sendAuthOTPtoUser,
  verifyAuthOTPbyUser,
};
