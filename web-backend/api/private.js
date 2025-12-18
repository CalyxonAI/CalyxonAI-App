// Import Functionalities
common = require("../common/common.js");
userSystem = require("./userSystem");
getAvailOppors = require("./getAvailiableOpportunities");

const app = common.createApp();
const pgPool = common.createPSQLPool();
const conf = common.loadConf();

// console.log(conf);
// console.log(conf.apiEndpoints.user.sendAuthOTPtoUser);
// console.log(conf.Auth0.clientSecret);
// console.log(conf.Auth0.clientID);
// console.log(conf.Auth0.domain);

// User System
app.post(conf.apiEndpoints.user.sendAuthOTPtoUser, async (req, res) => {
  const response = await userSystem.sendAuthOTPtoUser(
    req.body,
    conf.Auth0.domain,
    conf.Auth0.clientID,
    req.requestId
  );
  res.status(response.status).json(response.body);
});

app.post(conf.apiEndpoints.user.verifyAuthOTPbyUser, async (req, res) => {
  const response = await userSystem.verifyAuthOTPbyUser(
    req.body,
    conf.Auth0.domain,
    conf.Auth0.clientID,
    conf.Auth0.clientSecret,
    req.requestId
  );
  res.status(response.status).json(response.body);
});

// Get Availiable Opportunities
app.get(
  conf.apiEndpoints.other.getAvailiableOpportunities,
  async (req, res) => {
    const response = await getAvailOppors.getAvailiableOpportunities(
      pgPool,
      req.requestId
    );
    res.status(response.status).json(response.body);
  }
);

const PORT = conf.ports.servePages || 4000;
app.listen(PORT, () => {
  console.log(`Backend running on http://localhost:${PORT}`);
});
