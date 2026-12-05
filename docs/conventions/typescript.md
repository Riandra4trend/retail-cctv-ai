# TypeScript conventions

These rules come from the shared engineering standard, adapted to this web app (React 19, Vite,
react-router, TanStack Query, i18next, Vitest) and its Cloudflare Worker. They apply in full to every new
`.ts`/`.tsx` file. In an existing file, a change follows them for the code it touches and adds no new
violation; converting whole files is a separate, deliberate change, never a side effect.

Read the whole file before writing code, and again before calling the work done. The rule most often missed
on the second pass is **no plain strings**.

## Component signature

```tsx
const UsersPage: FC = (): ReactElement => { ... };

export const UserTable: FC<TUserTableProps> = (props): ReactElement => {
	return <table>{props.users.map(...)}</table>;
};
```

- The const carries `FC`, or `FC<TProps>` when the component takes props
- The return type `ReactElement` is written out, even though `FC` implies it
- Props are never destructured in the parameter list. The one exception is a props type with defaults or a
  rest element: the destructuring moves to the first line of the body, and the rest element is named `rest`

## Arrow functions only

Every function is an arrow function assigned to a `const`, including components, hooks, route modules and
default-exported helpers. Generators are the one exception, because an arrow function cannot be one.

## No plain strings

Every string that carries meaning is named once and referenced from there.

- **User-facing copy** (labels, status text, error messages, empty states, button text) lives in
  `frontend/src/i18n/locales/id.json` and `en.json`, always in both: `src/i18n/i18n.test.ts` fails when the keys
  differ. Components read it through `t(...)`. Copy outside React, such as the Worker's error envelope, sits in
  one messages object in its own module, never inline
- **Domain keys and enum-like values** (statuses, error codes, permission keys, header names, storage keys,
  log event names) live in an `as const` object next to their domain, with the union type derived from it:

  ```ts
  export const API_ERROR_CODE = { NETWORK_ERROR: "network_error", INVALID_RESPONSE: "invalid_response" } as const;
  export type TApiErrorCode = (typeof API_ERROR_CODE)[keyof typeof API_ERROR_CODE];
  ```

  Reference the constant at every call site, including comparisons and `switch` or lookup keys
- **Exempt**: CSS class names in `className`, and route paths handled by react-router's own API
- A placeholder for an empty value is `NOT_SET` (`"-"`) from `src/lib/format.ts`

## File size

200 lines at most per new file. Split by responsibility (one component, one hook, one module per concern), not
by chopping a file in half. Several existing files are larger; split one when a change gives a reason to,
starting with `src/api/types.ts`.

## Logic apart from UI

Components render and nothing else. Data fetching, mutations, derived state and business logic live in a hook
or a plain module (`use-*.ts`, `*Utils.ts`), never inline in JSX.

## No comments

Code has to read clearly enough that a comment adds nothing: rename, extract or restructure instead. A genuine
external constraint or workaround belongs in the pull request description or a README. Existing JSDoc stays
until its code is rewritten.

## Naming

- `T` for every `type` alias, including object shapes: `TUserTableProps`, `TApiErrorCode`
- `I` only for a literal `interface`, which is rare (declaration merging into a third-party module)
- `E` for enums and error classes

No inline object types on parameters: an input shape is a named type, and API shapes come from
`src/api/types.ts`, which mirrors `docs/api.md`.

## Conditionals and collections

`ts-pattern` and `@mobily/ts-belt`, which the standard uses for exhaustive matching and for array and object
helpers, are not dependencies of this app. Until someone adds them on purpose, write plain idiomatic code: a
lookup object or a function per case instead of a long `if`/`else` chain or a nested ternary, and native array
methods. A plain ternary for one true/false branch is fine.

## Explicit return types

Every function, arrow function and method declares its return type, exported or not, one line or many.

## Logging and errors

- Log through `src/lib/logger.ts` (browser) or the Worker's logger, never `console` directly. Lines are
  structured (`event` plus fields), levelled, redacted and throttled ([logging](../operations/logging.md))
- API failures are `ApiError` values with a stable `code` and the server's `request_id`. Show the localized text
  for the code (`errors.codes.<code>` in the locale files) and, for a server error, the request id as the
  reference. Never show `error.message` from an exception, a provider or the server verbatim

## Formatting and lint

Biome checks the files listed in `frontend/biome.json` (tabs, double quotes); add every new file to that list.
Older files keep their two-space, single-quote style until they are converted on purpose. `make check` runs
Biome and the strict `tsc` typecheck.

## No em dashes

The em dash (U+2014) is not used anywhere: not in code, copy, comments, tests or commit messages, and no
lookalike glyph stands in for it. Rewrite the sentence with a comma, a colon, parentheses or a full stop. A regular
expression that has to match one writes `\u2014`.
