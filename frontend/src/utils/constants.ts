export const APP_NAME = "KODEKS";
export const APP_TAGLINE = "Reconstructive Code Review Engine";
export const APP_VERSION = "V_02.4";

export const GITHUB_APP_INSTALL_URL =
  (import.meta as any).env?.VITE_GITHUB_APP_URL || "https://github.com/apps/kodeksByLakshin";

export const GITHUB_REPO_URL =
  (import.meta as any).env?.VITE_GITHUB_REPO_URL || "https://github.com/lakshinkhurana/kodeks";


export const SPEC_SECTIONS = {
  manifesto: "manifesto",
  architecture: "architecture",
  review: "review",
  methodology: "methodology",
  problem: "problem",
} as const;
