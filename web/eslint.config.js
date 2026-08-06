import pluginVue from 'eslint-plugin-vue'
import vueParser from 'vue-eslint-parser'
import tsParser from '@typescript-eslint/parser'
import tsPlugin from '@typescript-eslint/eslint-plugin'

// F-WEB-1 fix (2026-05-20): the previous config left vue-eslint-parser
// using its default (espree, JS-only) parser for `<script>` blocks, so
// every `<script setup lang="ts">` produced "Parsing error: Unexpected
// token" cascades (192 errors across the repo). Wiring the typescript
// parser as the inner script parser lets vue-eslint-parser hand the
// `<script>` body off to a real TS-aware AST builder, which in turn
// lets vue-plugin's rules actually inspect the code.
//
// Why this is enough (not a full @typescript-eslint setup): we only
// want vue/* rules to stop crashing. We are NOT enabling
// @typescript-eslint/eslint-plugin rules — that would require type
// information (`parserOptions.project`) and is a much larger surface.
// vue-tsc already provides type checking via `npm run typecheck`.
export default [
  { ignores: ['dist/**', 'public/wasm/**', 'node_modules/**'] },
  ...pluginVue.configs['flat/recommended'],
  {
    files: ['**/*.vue', '**/*.ts', '**/*.tsx'],
    plugins: {
      // Registered (not enabled) so that existing
      // `// eslint-disable-next-line @typescript-eslint/no-explicit-any`
      // pragmas in test files don't produce "rule not found" errors.
      // No @typescript-eslint/* rule is turned on here — vue-tsc owns
      // type checking via `npm run typecheck`.
      '@typescript-eslint': tsPlugin,
    },
    languageOptions: {
      parser: vueParser,
      parserOptions: {
        parser: tsParser,
        ecmaVersion: 'latest',
        sourceType: 'module',
        extraFileExtensions: ['.vue'],
      },
    },
    rules: {
      'vue/multi-word-component-names': 'off',
      'vue/no-v-html': 'off',
    },
  },
]
