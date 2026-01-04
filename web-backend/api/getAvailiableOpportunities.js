common = require("../common/common.js");

async function getAvailiableOpportunities(pool, reqID) {
  try {
    const { rows } = await pool.query(
      `SELECT opportunity_name, opportunity_id
      FROM opportunity_sectors
      WHERE min_subscription_to_unlock = 'free'`
    );

    return {
      status: 200,
      body: { success: true, body: { opportunities: rows } },
    };
  } catch (err) {
    return common.handleError("database", err);
  }
}

module.exports = {
  getAvailiableOpportunities,
};
