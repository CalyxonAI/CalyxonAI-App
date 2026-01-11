const fs = require("fs");
const path = require("path");
const conf = require("../../conf.json");

const mainDashboardPage = conf["paths"]["Frontend"]["dashboardPage"];
const dashboardPageComponents = conf["paths"]["Frontend"]["dashboardPageDir"];

const htmlReplace = {
  // External Scripts
  style: path.join(dashboardPageComponents, "style.css"),
  script: path.join(dashboardPageComponents, "script.js"),
  // Components
  navbar: path.join(dashboardPageComponents, "Components/navbar.html"),
  opportunities: path.join(
    dashboardPageComponents,
    "Components/opportunities.html"
  ),
  "settings-modal": path.join(
    dashboardPageComponents,
    "Components/settings-modal.html"
  ),
  // Constants
  getAvailOpporEndpoint: conf.apiEndpoints.other.getAvailiableOpportunities,
  logoutEndpoint: conf.apiEndpoints.user.logoutUser,
  getUserEndpoint: conf.apiEndpoints.user.getUser,
  editUserEndpoint: conf.apiEndpoints.user.editUser,
  homeURL: conf.urls.homePage,
};

function renderDashboardPage() {
  let html = fs.readFileSync(mainDashboardPage, "utf8");

  // // External Scripts Attachment
  // html = html.replace(
  //   "[[style]]",
  //   fs.readFileSync(path.join(dashboardPageComponents, "style.css"), "utf8")
  // );
  // html = html.replace(
  //   "[[script]]",
  //   fs.readFileSync(path.join(dashboardPageComponents, "script.js"), "utf8")
  // );

  // // Components Attachment
  // html = html.replace(
  //   "[[navbar]]",
  //   fs.readFileSync(
  //     path.join(dashboardPageComponents, "Components/navbar.html"),
  //     "utf8"
  //   )
  // );
  // html = html.replace(
  //   "[[opportunities]]",
  //   fs.readFileSync(
  //     path.join(dashboardPageComponents, "Components/opportunities.html"),
  //     "utf8"
  //   )
  // );
  // html = html.replace(
  //   "[[settings-modal]]",
  //   fs.readFileSync(
  //     path.join(dashboardPageComponents, "Components/settings-modal.html"),
  //     "utf8"
  //   )
  // );
  Object.entries(htmlReplace).forEach(([key, value]) => {
    html = html.replace(key, value);
  });

  return html;
}

module.exports = {
  renderDashboardPage,
};
