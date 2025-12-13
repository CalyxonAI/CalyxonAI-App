const express = require("express");
const cors = require("cors");
const { Client } = require("pg");

const app = express();
const client = new Client({
  connectionString:
    "postgres://admin:admin%23db001%40calyxonai@localhost:5432/testdb",
  // ssl: { rejectUnauthorized: false } // uncomment if your DB requires SSL
});

// middleware
app.use(cors()); // allow frontend to call backend
app.use(express.json()); // parse JSON body

app.get("/api/private/get_avail_oppor_sect", async (req, res) => {
  try {
    await client.connect();
    const res = await client.query(
      "SELECT opportunity_name, opportunity_id from opportunity_sectors where min_subscription_to_unlock = 'free"
    );
    console.log("Opportunity Sectors:", res.rows);
  } catch (err) {
    console.error("DB error", err);
  } finally {
    await client.end();
  }
  res.json({
    opportunities: res.rows,
  });
});

// start server
const PORT = 3001;
app.listen(PORT, () => {
  console.log(`Backend running on http://localhost:${PORT}`);
});
