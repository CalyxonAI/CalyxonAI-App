// db-client.js
require("dotenv").config(); // optional

const { Client } = require("pg");

const client = new Client({
  connectionString: "postgres://admin:admin#db001@calyxonai@localhost:5432/db", // e.g. postgres://user:pass@host:5432/db
  // ssl: { rejectUnauthorized: false } // uncomment if your DB requires SSL
});

async function main() {
  try {
    await client.connect();
    const res = await client.query("SELECT NOW() as now");
    console.log("DB time:", res.rows[0].now);
  } catch (err) {
    console.error("DB error", err);
  } finally {
    await client.end();
  }
}

main();
