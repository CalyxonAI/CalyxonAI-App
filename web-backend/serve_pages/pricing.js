const fs = require("fs");
const path = require("path");
const conf = require("../../conf.json");

const mainPricingPage = conf["paths"]["Frontend"]["pricingPage"];
const pricingPageComponents = conf["paths"]["Frontend"]["pricingPageDir"];

const htmlReplace = {
  // External Scripts
  style: fs.readFileSync(path.join(pricingPageComponents, "style.css")),
  script: fs.readFileSync(path.join(pricingPageComponents, "script.js")),
  // Components
  navbar: fs.readFileSync(
    path.join(pricingPageComponents, "Components/navbar.html"),
  ),
  body: fs.readFileSync(
    path.join(pricingPageComponents, "Components/body.html"),
  ),
  footer: fs.readFileSync(
    path.join(pricingPageComponents, "Components/footer.html"),
  ),
  // Constants
};

function renderPricingPage() {
  let html = fs.readFileSync(mainPricingPage, "utf8");

  Object.entries(htmlReplace).forEach(([key, value]) => {
    html = html.replace(`[[${key}]]`, value);
  });

  return html;
}

module.exports = {
  renderPricingPage,
};
