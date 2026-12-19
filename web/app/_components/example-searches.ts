import { parseSearchInput } from "../../lib/query";
import { EMPTY_SEARCH, SearchState, searchToUrl } from "../../lib/search-url";

// One-tap searches that show what the search box understands: an English budget, Hungarian words
// and a Hungarian budget. Each returns a result in the synthetic demo too.
export const EXAMPLE_SEARCHES: { text: string; lang?: string }[] = [
  { text: "black jacket under 15 000 Ft" },
  { text: "fekete kabát", lang: "hu" },
  { text: "piros ruha 15 000 Ft alatt", lang: "hu" },
];

// An example replaces the whole search, so earlier filters cannot hide its result.
export function exampleSearch(text: string): SearchState {
  return { ...EMPTY_SEARCH, ...parseSearchInput(text, "") };
}

// The address that opens the search page with the example already run.
export function exampleHref(text: string) {
  return `/?${searchToUrl(exampleSearch(text))}#results`;
}
