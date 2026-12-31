import { realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";

/** True in the file that node was asked to run. (`import.meta.main` needs Node 24.) Herdr runs mods through a link. */
export const isMain = (url) => Boolean(process.argv[1]) && realpathSync(process.argv[1]) === fileURLToPath(url);
