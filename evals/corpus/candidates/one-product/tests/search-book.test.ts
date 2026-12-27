import { afterAll, beforeAll, expect, test } from "vitest";
import { spawn, type ChildProcess } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { once } from "node:events";
import { searchUrl } from "../public/api.js";

let child: ChildProcess;
let dir: string;
let base: string;

beforeAll(async () => {
  dir = await mkdtemp(join(tmpdir(), "incident-lab-"));
  const env = { ...process.env, DATA_DIR: dir, PORT: "0", HOST: "127.0.0.1" };
  child = spawn(process.execPath, ["src/server.ts"], { env, stdio: ["ignore", "pipe", "inherit"] });
  const [chunk] = await once(child.stdout!, "data");
  const { listening } = JSON.parse(String(chunk).split("\n")[0]);
  base = `http://127.0.0.1:${listening.port}`;
});

afterAll(async () => {
  child.kill("SIGTERM");
  await once(child, "exit");
  await rm(dir, { recursive: true, force: true });
});

test("search from the browser finds the book", async () => {
  const response = await fetch(`${base}${searchUrl("Книга")}`);
  expect(await response.json()).toMatchObject({ products: [{ id: 1 }] });
});
