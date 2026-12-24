export const APP_NAME = "KODEKS";
export const APP_TAGLINE = "Reconstructive Code Review Engine";
export const APP_VERSION = "V_02.4";
export const PUBLIC_SITE_URL = "https://lakshinkhurana.github.io/kodeks/";

export const GITHUB_APP_INSTALL_URL =
  process.env.NEXT_PUBLIC_GITHUB_APP_URL || "https://github.com/apps/kodeksByLakshin";

export const GITHUB_REPO_URL =
  process.env.NEXT_PUBLIC_GITHUB_REPO_URL || "https://github.com/lakshinkhurana/kodeks";

export const DASHBOARD_URL =
  (process.env.NEXT_PUBLIC_KODEKS_URL || "").replace(/\/+$/, "") + "/login/github";

export const SPEC_SECTIONS = {
  manifesto: "manifesto",
  architecture: "architecture",
  review: "review",
  methodology: "methodology",
  problem: "problem",
} as const;
