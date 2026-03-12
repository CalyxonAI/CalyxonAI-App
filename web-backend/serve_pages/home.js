const fs = require("fs");
const path = require("path");
const conf = require("../../conf.json");

const mainHomePage = conf["paths"]["Frontend"]["homePage"];
const homePageComponents = conf["paths"]["Frontend"]["homePageDir"];

const htmlReplace = {
  // External Scripts
  style: fs.readFileSync(path.join(homePageComponents, "style.css")),
  script: fs.readFileSync(path.join(homePageComponents, "script.js")),
  // Components
  navbar: fs.readFileSync(
    path.join(homePageComponents, "Components/navbar.html"),
  ),
  hero_section: fs.readFileSync(
    path.join(homePageComponents, "Components/hero.html"),
  ),
  features_section: fs.readFileSync(
    path.join(homePageComponents, "Components/features.html"),
  ),
  how_it_works_section: fs.readFileSync(
    path.join(homePageComponents, "Components/how-it-works.html"),
  ),
  from_where_opps_section: fs.readFileSync(
    path.join(homePageComponents, "Components/where-from-opps.html"),
  ),
  start_searching_section: fs.readFileSync(
    path.join(homePageComponents, "Components/start-searching.html"),
  ),
  footer: fs.readFileSync(
    path.join(homePageComponents, "Components/footer.html"),
  ),
  "signup-modal": fs.readFileSync(
    path.join(homePageComponents, "Components/signup-modal.html"),
  ),
  "login-modal": fs.readFileSync(
    path.join(homePageComponents, "Components/login-modal.html"),
  ),
  "t&c-modal": fs.readFileSync(
    path.join(homePageComponents, "Components/t&c-modal.html"),
  ),
  // Constants
  getAvailCategoriesEndpoint: conf.apiEndpoints.other.getAvailiableCategories,
  sendOTPEndpoint: conf.apiEndpoints.user.sendAuthOTPtoUser,
  verifyOTPEndpoint: conf.apiEndpoints.user.verifyAuthOTPbyUser,
  loginEndpoint: conf.apiEndpoints.user.loginUser,
  signupEndpoint: conf.apiEndpoints.user.signupUser,
  logoutEndpoint: conf.apiEndpoints.user.logoutUser,
  getUserEndpoint: conf.apiEndpoints.user.getUser,
};

function renderHomePage() {
  let html = fs.readFileSync(mainHomePage, "utf8");

  // // External Scripts
  // html = html.replace(
  //   "[[style]]",
  //   fs.readFileSync(fs.readFileSync(path.join(homePageComponents, "style.css"), "utf8"))
  // );
  // html = html.replace(
  //   "[[script]]",
  //   fs.readFileSync(fs.readFileSync(path.join(homePageComponents, "script.js"), "utf8"))
  // );
  // // Components
  // html = html.replace(
  //   "[[navbar]]",
  //   fs.readFileSync(
  //     fs.readFileSync(path.join(homePageComponents, "Components/navbar.html")),
  //     "utf8"
  //   )
  // );
  // html = html.replace(
  //   "[[hero_section]]",
  //   fs.readFileSync(
  //     fs.readFileSync(path.join(homePageComponents, "Components/hero.html")),
  //     "utf8"
  //   )
  // );
  // html = html.replace(
  //   "[[features_section]]",
  //   fs.readFileSync(
  //     fs.readFileSync(path.join(homePageComponents, "Components/features.html")),
  //     "utf8"
  //   )
  // );
  // html = html.replace(
  //   "[[how_it_works_section]]",
  //   fs.readFileSync(
  //     fs.readFileSync(path.join(homePageComponents, "Components/how-it-works.html")),
  //     "utf8"
  //   )
  // );
  // html = html.replace(
  //   "[[from_where_opps_section]]",
  //   fs.readFileSync(
  //     fs.readFileSync(path.join(homePageComponents, "Components/sample-opportunities.html")),
  //     "utf8"
  //   )
  // );
  // html = html.replace(
  //   "[[pricing_section]]",
  //   fs.readFileSync(
  //     fs.readFileSync(path.join(homePageComponents, "Components/pricing.html")),
  //     "utf8"
  //   )
  // );
  // html = html.replace(
  //   "[[footer]]",
  //   fs.readFileSync(
  //     fs.readFileSync(path.join(homePageComponents, "Components/footer.html")),
  //     "utf8"
  //   )
  // );
  // html = html.replace(
  //   "[[signup-modal]]",
  //   fs.readFileSync(
  //     fs.readFileSync(path.join(homePageComponents, "Components/signup-modal.html")),
  //     "utf8"
  //   )
  // );
  // html = html.replace(
  //   "[[login-modal]]",
  //   fs.readFileSync(
  //     fs.readFileSync(path.join(homePageComponents, "Components/login-modal.html")),
  //     "utf8"
  //   )
  // );
  // html = html.replace(
  //   "[[t&c-modal]]",
  //   fs.readFileSync(
  //     fs.readFileSync(path.join(homePageComponents, "Components/t&c-modal.html")),
  //     "utf8"
  //   )
  // );
  // // Constants
  // html = html.replace(
  //   "[[getAvailOpporEndpoint]]",
  //   conf.apiEndpoints.other.getAvailiableOpportunities
  // );

  // html = html.replace(
  //   "[[sendOTPEndpoint]]",
  //   conf.apiEndpoints.user.sendAuthOTPtoUser
  // );
  // html = html.replace(
  //   "[[verifyOTPEndpoint]]",
  //   conf.apiEndpoints.user.verifyAuthOTPbyUser
  // );
  // html = html.replace("[[signupEndpoint]]", conf.apiEndpoints.user.signupUser);
  // html = html.replace("[[loginEndpoint]]", conf.apiEndpoints.user.loginUser);
  // html = html.replace("[[logoutEndpoint]]", conf.apiEndpoints.user.logoutUser);
  // html = html.replace("[[getUserEndpoint]]", conf.apiEndpoints.user.getUser);

  Object.entries(htmlReplace).forEach(([key, value]) => {
    html = html.replace(`[[${key}]]`, value);
  });

  return html;
}

module.exports = {
  renderHomePage,
};
