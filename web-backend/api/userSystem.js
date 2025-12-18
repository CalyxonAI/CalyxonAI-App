async function sendOTPtoUser(reqBody, auth0Domain, auth0ClientID, reqID) {
  const { email } = reqBody;

  try {
    const response = await fetch(
      `https://${process.env.AUTH0_DOMAIN}/passwordless/start`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          client_id: process.env.AUTH0_CLIENT_ID,
          connection: "email",
          email,
          send: "code",
        }),
      }
    );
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
};
