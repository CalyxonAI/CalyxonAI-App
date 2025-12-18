// Import Libraries
const express = require("express");
const cors = require("cors");
const conf = require("../../conf.json");

// Import Functionalities
common = require("../common/common.js");
userSystem = require("./userSystem");
getAvailOppors = require("./getAvailiableOpportunities");

const app = common.createApp();
const pgPool = common.createPSQLPool();

// User System
app.post(conf.apiEndpoints.user.sendAuthOTPtoUser, async (req, res) => {
  const response = await userSystem.sendAuthOTPtoUser(
    req.body,
    pgPool,
    req.requestId
  );
  res.status(response.status).json(response.body);
});

app.post(conf.apiEndpoints.user.verifyAuthOTPbyUser, async (req, res) => {
  const response = await userSystem.sendAuthOTPtoUser(
    req.body,
    pgPool,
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
