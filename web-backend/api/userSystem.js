async function signUpUser(name, email, company, website, categories) {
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
