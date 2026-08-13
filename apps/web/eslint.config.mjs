// eslint-config-next 16 ships flat configs directly, so no FlatCompat shim.
import nextCoreWebVitals from "eslint-config-next/core-web-vitals";
import nextTypescript from "eslint-config-next/typescript";

const config = [
  {
    // public/maplibre is a verbatim copy of a built library.
    ignores: [".next/**", "node_modules/**", "next-env.d.ts", "public/maplibre/**"],
  },
  ...nextCoreWebVitals,
  ...nextTypescript,
  {
    rules: {
      // The brief is explicit: no `any` in TypeScript.
      "@typescript-eslint/no-explicit-any": "error",
      "@typescript-eslint/consistent-type-imports": [
        "error",
        { prefer: "type-imports", fixStyle: "inline-type-imports" },
      ],
    },
  },
];

export default config;
