import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { NextConfig } from "next";

const config: NextConfig = {
  agentRules: false,
  turbopack: { root: resolve(dirname(fileURLToPath(import.meta.url)), "../..") },
};

export default config;
