import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import createMDX from "@next/mdx";
import type { NextConfig } from "next";

const config: NextConfig = {
  agentRules: false,
  pageExtensions: ["js", "jsx", "ts", "tsx", "mdx"],
  turbopack: { root: resolve(dirname(fileURLToPath(import.meta.url)), "../..") },
};

export default createMDX()(config);
