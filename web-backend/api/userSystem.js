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
