common = require("../common/common.js");

async function getAvailiableCategories(
  pool,
  availCategoryTableName,
  availCategoryTableCols,
  reqID,
) {
  try {
    const { rows } = await pool.query(
      `SELECT ${availCategoryTableCols.category_name}, ${availCategoryTableCols.category_id}
      FROM ${availCategoryTableName}
      WHERE ${availCategoryTableCols.min_subscription_to_unlock} = 'free'`,
    );

    return {
      status: 200,
      body: { success: true, body: { categories: rows } },
    };
  } catch (err) {
    return common.handleError("database", err);
  }
}

async function getOpportunities(
  pool,
  opportunitiesTableName,
  opportunitiesTableCols,
  session,
  sessionSecret,
  reqID,
) {
  try {
    // Authenticate user
    if (!session) {
      return common.handleError("auth", "NOT_AUTHENTICATED");
    }

    const jwt = require("jsonwebtoken");
    let decoded;
    try {
      decoded = jwt.verify(session, sessionSecret);
    } catch (err) {
      return common.handleError("auth", "INVALID_SESSION");
    }

    const { uid: userEmail, exp } = decoded;

    // Check if session expired
    if (Date.now() >= exp * 1000) {
      return common.handleError("auth", "SESSION_EXPIRED");
    }

    // Get opportunities for this user
    const { rows } = await pool.query(
      `SELECT 
        ${opportunitiesTableCols.opportunity_id},
        ${opportunitiesTableCols.title},
        ${opportunitiesTableCols.summary},
        ${opportunitiesTableCols.reason},
        ${opportunitiesTableCols.who_to_contact},
        ${opportunitiesTableCols.suggested_outreach_angle},
        ${opportunitiesTableCols.categories},
        ${opportunitiesTableCols.time_found},
        ${opportunitiesTableCols.confidence},
        ${opportunitiesTableCols.tags},
        ${opportunitiesTableCols.target_company},
        ${opportunitiesTableCols.sources},
	${opportunitiesTableCols.filter_chain},
	${opportunitiesTableCols.filter_sector},
	${opportunitiesTableCols.filter_seeking}
      FROM ${opportunitiesTableName}
      ` + // WHERE ${opportunitiesTableCols.for_email} = $1
        `ORDER BY ${opportunitiesTableCols.confidence} DESC, ${opportunitiesTableCols.time_found} DESC`,
      // [userEmail],
    );

    return {
      status: 200,
      body: { success: true, body: { opportunities: rows } },
    };
  } catch (err) {
    return common.handleError("database", err);
  }
}

async function getFilters(pool, filtersTableName, filtersTableCols, reqID) {
  try {
    const { rows } = await pool.query(
      `SELECT ${filtersTableCols.filter_type}, ${filtersTableCols.filter_name}, ${filtersTableCols.filter_description}, ${filtersTableCols.filter_text_id}
      FROM ${filtersTableName} ORDER BY ${filtersTableCols.filter_id}`,
    );

    return {
      status: 200,
      body: { success: true, body: { filters: rows } },
    };
  } catch (err) {
    return common.handleError("database", err);
  }
}

module.exports = {
  getAvailiableCategories,
  getOpportunities,
  getFilters,
};
