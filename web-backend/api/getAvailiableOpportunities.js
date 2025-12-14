// common = require("./common");

async function getAvailiableOpportunities(pool) {
  const { rows } = await pool.query(
    `SELECT opportunity_name, opportunity_id
   FROM opportunity_sectors
   WHERE min_subscription_to_unlock = 'free'`
  );
  return rows;
}

module.exports = {
  getAvailiableOpportunities,
};
