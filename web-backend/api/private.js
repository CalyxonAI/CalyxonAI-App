// Import Libraries
const express = require("express");
const cors = require("cors");
const conf = require("../../conf.json");
console.log(conf);

// Import Functionalities
signUpUser = require("./sign_up");
getAvailOppors = require("./get_availiable_opportunity_sectors");

const app = express();

// middleware
app.use(cors()); // Cross-Origin Resource Sharing
app.use(express.json()); // to parse JSON bodies

// User System
// app.post("/api/private/auth/sign_up_user", async (req, res) => {
//   // Sign Up of User
//   try {
//     const { name, email, company, website, categories } = req.body;
//     signUpUser(name, email, company, website, categories);
//     res.json({ success: true, message: "User signed up successfully" });
//   } catch (err) {
//     console.error("DB error:", err);
//     res.status(500).json({ success: false, error: "Database error" });
//   }
// });

const PORT = 3002;
app.listen(PORT, () => {
  console.log(`Backend running on http://localhost:${PORT}`);
});
