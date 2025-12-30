function renderDashboardPage() {
  const fs = require("fs");
  const path = require("path");
  const conf = require("../../conf.json");

  const mainDashboardPage = conf["paths"]["Frontend"]["dashboardPage"];
  const dashboardPageComponents = conf["paths"]["Frontend"]["dashboardPageDir"];

  let html = fs.readFileSync(mainDashboardPage, "utf8");

  //   html = html.replace(
  //     "[[style]]",
  //     fs.readFileSync(path.join(authPageComponents, "style.css"), "utf8")
  //   );
  //   html = html.replace(
  //     "[[script]]",
  //     fs.readFileSync(path.join(authPageComponents, "script.js"), "utf8")
  //   );

  return html;
}

module.exports = {
  renderDashboardPage,
};
