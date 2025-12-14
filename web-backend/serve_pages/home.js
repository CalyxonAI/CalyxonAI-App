const express = require("express");
const fs = require("fs");
const path = require("path");
const conf = require("../../conf.json");

const app = express();

const mainHomePage = conf["paths"]["Frontend"]["homePage"]; // "/home/webmain/htdocs/calyxonai.com/index copy.html";
const homePageComponents = conf["paths"]["Frontend"]["homePageDir"];

function renderPage() {
  let html = fs.readFileSync(mainHomePage, "utf8");

  html = html.replace(
    "[[style]]",
    fs.readFileSync(path.join(homePageComponents, "style.css"), "utf8")
  );
  html = html.replace(
    "[[navbar]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/navbar.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[hero_section]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/hero.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[features_section]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/features.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[how_it_works_section]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/how-it-works.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[sample_opportunities_sections]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/sample-opportunities.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[pricing_section]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/pricing.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[footer]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/footer.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[signup-modal]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/signup-modal.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[t&c-modal]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/t&c-modal.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[script]]",
    fs.readFileSync(path.join(homePageComponents, "script.js"), "utf8")
  );

  html = html.replace(
    "[[get_avail_oppor_endpoint]]",
    conf["apiEndpoints"]["getAvailiableOpportunities"]
  );
  html = html.replace("[[signup_endpoint]]", conf["apiEndpoints"]["signup"]);

  return html;
}

app.get("/", (req, res) => {
  const html = renderPage();
  res.send(html);
});

app.listen(3000, () => {
  console.log("Home Page backend renderer running in port 3000");
});
