async function sendOTPtoUser(reqBody) {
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
      console.error("Auth0 OTP error:", data);

      return res.status(429).json({
        error: "Unable to send OTP right now. Try again later.",
      });
    }

    // Always respond success (even if email doesn't exist)
    res.json({ ok: true });
  } catch (err) {}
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
