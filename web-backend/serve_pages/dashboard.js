function renderDashboardPage() {
  const fs = require("fs");
  const path = require("path");
  const conf = require("../../conf.json");

  const mainDashboardPage = conf["paths"]["Frontend"]["dashboardPage"];
  const dashboardPageComponents = conf["paths"]["Frontend"]["dashboardPageDir"];

  let html = fs.readFileSync(mainDashboardPage, "utf8");

  // External Scripts Attachment
  html = html.replace(
    "[[style]]",
    fs.readFileSync(path.join(dashboardPageComponents, "style.css"), "utf8")
  );
  html = html.replace(
    "[[script]]",
    fs.readFileSync(path.join(dashboardPageComponents, "script.js"), "utf8")
  );

  // Components Attachment
  html = html.replace(
    "[[navbar]]",
    fs.readFileSync(
      path.join(dashboardPageComponents, "Components/navbar.js"),
      "utf8"
    )
  );
  html = html.replace(
    "[[opportunities]]",
    fs.readFileSync(
      path.join(dashboardPageComponents, "Components/opportunities.js"),
      "utf8"
    )
  );
  html = html.replace(
    "[[settings-modal]]",
    fs.readFileSync(
      path.join(dashboardPageComponents, "Components/settings-modal.js"),
      "utf8"
    )
  );

  return html;
}

module.exports = {
  renderDashboardPage,
};
