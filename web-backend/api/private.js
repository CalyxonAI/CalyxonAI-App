// Import Functionalities
common = require("../common/common.js");
userSystem = require("./userSystem");
getAvailOppors = require("./getAvailiableOpportunities");

const app = common.createApp();
const pgPool = common.createPSQLPool();
const conf = common.loadConf();

// User System
app.post(conf.apiEndpoints.user.sendAuthOTPtoUser, async (req, res) => {
  // const response = await userSystem.sendAuthOTPtoUser(
  //   req.body,
  //   conf.Auth0.domain,
  //   conf.Auth0.clientID,
  //   req.requestId
  // );
  // res.status(response.status).json(response.body);
  common.apiFunc(userSystem.sendAuthOTPtoUser, res, [
    req.body,
    conf.Auth0.domain,
    conf.Auth0.clientID,
    req.requestId,
  ]);
});

app.post(conf.apiEndpoints.user.verifyAuthOTPbyUser, async (req, res) => {
  // const response = await userSystem.verifyAuthOTPbyUser(
  //   req.body,
  //   conf.Auth0.domain,
  //   conf.Auth0.clientID,
  //   conf.Auth0.clientSecret,
  //   req.requestId
  // );
  // res.cookie(response.cookies[0].name, id_token, {
  //   httpOnly: true,
  //   secure: true,
  //   sameSite: "lax",
  // });
  // res.status(response.status).json(response.body);
  common.apiFunc(userSystem.verifyAuthOTPbyUser, res, [
    req.body,
    conf.Auth0.domain,
    conf.Auth0.clientID,
    conf.Auth0.clientSecret,
    req.requestId,
  ]);
});

app.post(conf.apiEndpoints.user.signupUser, async (req, res) => {
  console.log(req.cookies);
  common.apiFunc(userSystem.signup, res, [
    req.body,
    req.cookies.userIDToken,
    pgPool,
    conf.database.tableNames.users,
    conf.other.sessionSecret,
    req.requestId,
  ]);
});

app.post(conf.apiEndpoints.user.loginUser, async (req, res) => {
  console.log(req.cookies);
  common.apiFunc(userSystem.login, res, [
    req.body,
    req.cookies.userIDToken,
    pgPool,
    conf.database.tableNames.users,
    conf.other.sessionSecret,
    req.requestId,
  ]);
});

// Get Availiable Opportunities
app.get(
  conf.apiEndpoints.other.getAvailiableOpportunities,
  async (req, res) => {
    // const response = await getAvailOppors.getAvailiableOpportunities(
    //   pgPool,
    //   req.requestId
    // );
    // res.status(response.status).json(response.body);
    common.apiFunc(getAvailOppors.getAvailiableOpportunities, res, [
      pgPool,
      req.requestId,
    ]);
  }
);

const PORT = conf.ports.apiPrivate || 4000;
app.listen(PORT, () => {
  console.log(`Backend running on http://localhost:${PORT}`);
});
