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
app.post(conf["apiEndpoints"]["sendAuthOTPtoUser"], async (req, res) => {
  const response = await userSystem.sendAuthOTPtoUser(req.body, pgPool);
  res.status(response.status).json(response.body);
});

app.post(conf["apiEndpoints"]["verifyAuthOTPbyUser"], async (req, res) => {
  const response = await userSystem.sendAuthOTPtoUser(req.body, pgPool);
  res.status(response.status).json(response.body);
});

// Get Availiable Opportunities
app.get(
  conf["apiEndpoints"]["getAvailiableOpportunities"],
  async (req, res) => {
    const response = await getAvailOppors.getAvailiableOpportunities(pgPool);
    res.status(response.status).json(response.body);
  }
);

const PORT = 4000;
app.listen(PORT, () => {
  console.log(`Backend running on http://localhost:${PORT}`);
});
