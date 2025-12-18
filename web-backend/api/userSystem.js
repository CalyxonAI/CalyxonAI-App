async function sendAuthOTPtoUser(reqBody, auth0Domain, auth0ClientID, reqID) {
  const { email } = reqBody;

  try {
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
      let returnError = common.logError(data);
      return {
        status: 500,
        body: {
          success: false,
          body: { errorCode: returnError.code, error: returnError.body },
        },
      };
    }

    return {
      status: 200,
      body: { success: true, body: {} },
    };
  } catch (err) {
    let returnError = common.logError(err);
    return {
      status: 500,
      body: {
        success: false,
        body: { errorCode: returnError.code, error: returnError.body },
      },
    };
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
      let returnError = common.logError(data);
      return {
        status: 500,
        body: {
          success: false,
          body: { errorCode: returnError.code, error: returnError.body },
        },
      };
    }

    const { id_token } = await tokenRes.json();
    // const decoded = jwt.decode(id_token);

    // const auth0Id = decoded.sub;
    // const userEmail = decoded.email;

    // let user = await db.query("SELECT * FROM users WHERE auth0_id = $1", [
    //   auth0Id,
    // ]);

    // if (!user.rows.length) {
    //   await db.query(
    //     `INSERT INTO users (auth0_id, email, name, company_name, opportunities)
    //  VALUES ($1, $2, $3, $4, $5)`,
    //     [auth0Id, userEmail, name, company, opportunities]
    //   );
    // }
    // const sessionToken = createSignedSession({ auth0Id });

    // res.cookie("session", sessionToken, {
    //   httpOnly: true,
    //   secure: true,
    //   sameSite: "lax",
    // });

    // res.json({ ok: true });

    return {
      status: 200,
      body: { success: true, body: { id: id_token } },
    };
  } catch (err) {
    let returnError = common.logError(err);
    return {
      status: 500,
      body: {
        success: false,
        body: { errorCode: returnError.code, error: returnError.body },
      },
    };
  }
}

async function signUpUser(reqBody) {
  const { name, email, company, website, categories } = reqBody;

  console.log("Received signup data:", {
    name,
    email,
    company,
    website,
    categories,
  });
}

module.exports = {
  signUpUser,
  sendAuthOTPtoUser,
  verifyAuthOTPbyUser,
};
