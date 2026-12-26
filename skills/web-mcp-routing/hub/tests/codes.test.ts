// The codes are the contract of the Hub's lines: programs read them, while each sentence may be reworded.
import { expect, test } from "bun:test";
import { CODES } from "../says";

test("the Hub's lines carry these codes and no other", () => {
	expect(CODES).toEqual([
		"key-invalid",
		"may-have-run",
		"in-doubt",
		"no-usable-key",
		"browser-ended",
		"keys-file",
		"job-key",
		"not-listed",
	]);
});
