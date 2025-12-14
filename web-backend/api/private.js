// Import Libraries
const express = require("express");
const cors = require("cors");
const conf = require("../../conf.json");

// Import Functionalities
common = require("./common");
userSystem = require("./userSystem");
getAvailOppors = require("./getAvailiableOpportunities");

const app = express();
const pgPool = common.createPSQLPool();

// middleware
app.use(cors()); // Cross-Origin Resource Sharing
app.use(express.json()); // to parse JSON bodies

// User System
app.post(conf["apiEndpoints"]["signup"], async (req, res) => {
  // Sign Up of User
  try {
    const { name, email, company, website, categories } = req.body;
    userSystem.signUpUser(name, email, company, website, categories);
    res.json({ success: true, message: "User signed up successfully" });
  } catch (err) {
    let returnError = common.logError(err);
    res.status(500).json({ success: false, error: returnError });
  }
});

// Get Availiable Opportunities
console.log(conf["apiEndpoints"]["getAvailiableOpportunities"]);
app.get(
  conf["apiEndpoints"]["getAvailiableOpportunities"],
  async (req, res) => {
    try {
      const opportunities = await getAvailOppors.getAvailiableOpportunities(
        pgPool
      );
      res.json({ success: true, opportunities });
    } catch (err) {
      let returnError = common.logError(err);
      console.log(err);
      res.status(500).json({ success: false, error: returnError });
    }
  }
);

const PORT = 4000;
app.listen(PORT, () => {
  console.log(`Backend running on http://localhost:${PORT}`);
});
