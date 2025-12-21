function renderHomePage() {
  const fs = require("fs");
  const path = require("path");
  const conf = require("../../conf.json");

  const mainHomePage = conf["paths"]["Frontend"]["homePage"];
  const homePageComponents = conf["paths"]["Frontend"]["homePageDir"];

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
    "[[login-modal]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/login-modal.html"),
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
    "[[getAvailOpporEndpoint]]",
    conf.apiEndpoints.other.getAvailiableOpportunities
  );
  html = html.replace("[[signupEndpoint]]", conf.apiEndpoints.user.signupUser);
  html = html.replace("[[loginEndpoint]]", conf.apiEndpoints.user.loginUser);
  html = html.replace(
    "[[sendOTPEndpoint]]",
    conf.apiEndpoints.user.sendAuthOTPtoUser
  );
  html = html.replace(
    "[[verifyOTPEndpoint]]",
    conf.apiEndpoints.user.verifyAuthOTPbyUser
  );

  html = html.replace("[[signup_url]]", conf["urls"]["signupPage"]);
  html = html.replace("[[login_url]]", conf["urls"]["loginPage"]);

  return html;
}

module.exports = {
  renderHomePage,
};
