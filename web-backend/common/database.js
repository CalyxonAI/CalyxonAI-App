const { Pool } = require("pg");

function createPSQLPool(host, port, user, password, database) {
  const pool = new Pool({
    connectionString:
      "postgres://devmain:devmain%23db004%40calyxonai@localhost:5432/testdb",
  });
  return pool;
}

module.exports = {
  createPSQLPool,
};
