function renderAuthPage(signup = true) {
  const fs = require("fs");
  const path = require("path");
  const conf = require("../../conf.json");

  const mainAuthPage = conf["paths"]["Frontend"]["authPage"];
  const authPageComponents = conf["paths"]["Frontend"]["authPageDir"];

  let html = fs.readFileSync(mainAuthPage, "utf8");

  html = html.replace(
    "[[style]]",
    fs.readFileSync(path.join(authPageComponents, "style.css"), "utf8")
  );
  html = html.replace(
    "[[script]]",
    fs.readFileSync(path.join(authPageComponents, "script.js"), "utf8")
  );

  html = html.replace("[[currentMode]]", signup == "true" ? "signup" : "login");
  html = html.replace(
    "[[getAvailOpporEndpoint]]",
    conf["apiEndpoints"]["getAvailiableOpportunities"]
  );

  return html;
}

module.exports = {
  renderAuthPage,
};
