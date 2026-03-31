// Import Functionalities
common = require("../common/common.js");
userSystem = require("./userSystem");
getAvailOppors = require("./getAvailiableOpportunities");
billing = require("./billing");

const app = common.createApp();
const conf = common.loadConf();

const pgPool = common.createPSQLPool(
  conf.database.host,
  conf.database.port,
  conf.database.users[conf.env].username,
  conf.database.users[conf.env].password,
  conf.database.dbNames[conf.env]
);

// User System
app.post(conf.apiEndpoints.user.sendAuthOTPtoUser, async (req, res) => {
  common.apiFunc(userSystem.sendAuthOTPtoUser, res, [
    req.body,
    conf.Auth0.domain,
    conf.Auth0.clientID,
    req.requestId,
  ]);
});

app.post(conf.apiEndpoints.user.verifyAuthOTPbyUser, async (req, res) => {
  common.apiFunc(userSystem.verifyAuthOTPbyUser, res, [
    req.body,
    conf.Auth0.domain,
    conf.Auth0.clientID,
    conf.Auth0.clientSecret,
    req.requestId,
  ]);
});

app.post(conf.apiEndpoints.user.signupUser, async (req, res) => {
  common.apiFunc(userSystem.signup, res, [
    req.body,
    req.cookies.userIDToken,
    pgPool,
    conf.database.tables.users.name,
    conf.database.tables.users.columns,
    conf.other.sessionSecret,
    req.requestId,
  ]);
});

app.post(conf.apiEndpoints.user.loginUser, async (req, res) => {
  common.apiFunc(userSystem.login, res, [
    req.body,
    req.cookies.userIDToken,
    pgPool,
    conf.database.tables.users.name,
    conf.database.tables.users.columns,
    conf.other.sessionSecret,
    req.requestId,
  ]);
});

app.get(conf.apiEndpoints.user.logoutUser, async (req, res) => {
  common.apiFunc(userSystem.logout, res, []);
});

app.get(conf.apiEndpoints.user.getUser, async (req, res) => {
  common.apiFunc(userSystem.getUser, res, [
    req.cookies.session,
    conf.other.sessionSecret,
    pgPool,
    conf.database.tables.users.name,
    conf.database.tables.users.columns,
    req.requestId,
  ]);
});

app.post(conf.apiEndpoints.user.editUser, async (req, res) => {
  common.apiFunc(userSystem.editUser, res, [
    req.body,
    req.cookies.session,
    conf.other.sessionSecret,
    pgPool,
    conf.database.tables.users.name,
    conf.database.tables.users.columns,
    req.requestId,
  ]);
});

// Get Opportunities and Categories
app.get(conf.apiEndpoints.other.getAvailiableCategories, async (req, res) => {
  common.apiFunc(getAvailOppors.getAvailiableCategories, res, [
    pgPool,
    conf.database.tables.availiableCategories.name,
    conf.database.tables.availiableCategories.columns,
    req.requestId,
  ]);
});

app.get(conf.apiEndpoints.other.getOpportunities, async (req, res) => {
  common.apiFunc(getAvailOppors.getOpportunities, res, [
    pgPool,
    conf.database.tables.opportunities.name,
    conf.database.tables.opportunities.columns,
    req.cookies.session,
    conf.other.sessionSecret,
    req.requestId,
  ]);
});

app.get(conf.apiEndpoints.other.getFilters, async (req, res) => {
  common.apiFunc(getAvailOppors.getFilters, res, [
    pgPool,
    conf.database.tables.filters.name,
    conf.database.tables.filters.columns,
    req.requestId,
  ]);
});

// Billing (Stripe Checkout)
app.post(conf.apiEndpoints.billing.createCheckoutSession, async (req, res) => {
  common.apiFunc(billing.createCheckoutSession, res, [
    req.body,
    req.cookies.session,
    conf.other.sessionSecret,
    pgPool,
    conf.database.tables.users.name,
    conf.database.tables.users.columns,
    conf.stripe,
    req.requestId,
  ]);
});

app.get(conf.apiEndpoints.billing.getSubscriptionStatus, async (req, res) => {
  common.apiFunc(billing.getSubscriptionStatus, res, [
    req.cookies.session,
    conf.other.sessionSecret,
    pgPool,
    conf.database.tables.users.name,
    conf.database.tables.users.columns,
    req.requestId,
  ]);
});

app.post(conf.apiEndpoints.billing.stripeWebhook, async (req, res) => {
  const signature = req.headers["stripe-signature"];
  const response = await billing.handleStripeWebhook(
    req.rawBody,
    signature,
    conf.stripe,
    pgPool,
    conf.database.tables.users.name,
    conf.database.tables.users.columns,
    req.requestId,
  );

  res.status(response.status).json(response.body);
});

const PORT = conf.ports.apiPrivate || 4000;
app.listen(PORT, () => {
  console.log(`Backend running on http://localhost:${PORT}`);
});
