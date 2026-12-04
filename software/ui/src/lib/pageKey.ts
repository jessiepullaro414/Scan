/**
 * The React key of a page (App.tsx PageFor): a page that shows one scan or one project is remounted when the route
 * moves to another scan or project, so no state of the previous one (a half-made measurement, report pictures, the
 * laser cloud, readings) survives a change made in place (a "Mesh ready / Open result" notice, Back).
 */
import type { Route } from "./router";

export function pageKey(route: Route): string | undefined {
  switch (route.name) {
    case "viewer":
    case "process":
      return `${route.pid}/${route.sid}`;
    case "align":
      return route.pid;
    default:
      return undefined;
  }
}
