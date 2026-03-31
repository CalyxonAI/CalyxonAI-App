const fs = require("fs");
const path = require("path");
const conf = require("../../conf.json");

const mainDashboardPage = conf["paths"]["Frontend"]["dashboardPage"];
const dashboardPageComponents = conf["paths"]["Frontend"]["dashboardPageDir"];

const htmlReplace = {
  // External Scripts
  style: fs.readFileSync(path.join(dashboardPageComponents, "style.css")),
  script: fs.readFileSync(path.join(dashboardPageComponents, "script.js")),
  // Components
  navbar: fs.readFileSync(
    path.join(dashboardPageComponents, "Components/navbar.html")
  ),
  opportunities: fs.readFileSync(
    path.join(dashboardPageComponents, "Components/opportunities.html")
  ),
  "settings-modal": fs.readFileSync(
    path.join(dashboardPageComponents, "Components/settings-modal.html")
  ),
  // Constants
  getAvailCategoriesEndpoint: conf.apiEndpoints.other.getAvailiableCategories,
  getOpportunitiesEndpoint: conf.apiEndpoints.other.getOpportunities,
  getFiltersEndpoint: conf.apiEndpoints.other.getFilters,
  logoutEndpoint: conf.apiEndpoints.user.logoutUser,
  getUserEndpoint: conf.apiEndpoints.user.getUser,
  editUserEndpoint: conf.apiEndpoints.user.editUser,
  getSubscriptionStatusEndpoint: conf.apiEndpoints.billing.getSubscriptionStatus,
  homeURL: conf.urls.homePage,
};

function renderDashboardPage() {
  let html = fs.readFileSync(mainDashboardPage, "utf8");

  Object.entries(htmlReplace).forEach(([key, value]) => {
    html = html.replace(`[[${key}]]`, value);
  });

  return html;
}

module.exports = {
  renderDashboardPage,
};
