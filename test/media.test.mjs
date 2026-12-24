import assert from "assert";
import sinon from "sinon";
import { Location } from "../src/presenters/location.mjs";
import { Media, getMedia, getMedium, insertMedium, updateMedium, deleteMedium } from "../src/presenters/media.mjs"

global.fetch = () => { };
global.window = {
    btoa: value => value
};

describe("media", function () {
    let fetchStub;

    beforeEach(() => {
        fetchStub = sinon.stub(global, 'fetch');
    });
    afterEach(() => {
        fetchStub.restore();
    });
    it("getMedia", async function () {
        fetchStub.returns(Promise.resolve({ ok: true, json: () => Promise.resolve([{ id: 1, url: "https://5dworldmap.com/foobar.png", type: "image/png", categories: ["foo", "bar"], address: "foo", description: "foo bar baz", username: "foobar", location: { type: "Point", coordinates: [105.85271637244875, 21.028344772352863] }, collection: null, created_at: "1970-01-01T09:00:00Z" }]) }));

        assert.equal(true, Array.isArray(await getMedia("image/png")));
    });
    it("getMedium", async function () {
        fetchStub.returns(Promise.resolve({ ok: true, json: () => Promise.resolve({ id: 1, url: "https://5dworldmap.com/foobar.png", type: "image/png", categories: ["foo", "bar"], address: "foo", description: "foo bar baz", username: "foobar", location: { type: "Point", coordinates: [105.85271637244875, 21.028344772352863] }, collection: null, created_at: "1970-01-01T09:00:00Z" }) }));

        assert.equal(true, await getMedium(1) instanceof Media);
    });
    it("treats an empty 404 and a successful null response as missing media", async function () {
        const json = sinon.stub();
        fetchStub.resolves({ ok: false, status: 404, json });
        assert.strictEqual(await getMedium(1), null);
        sinon.assert.notCalled(json);

        fetchStub.resolves({ ok: true, status: 200, json: async () => null });
        assert.strictEqual(await getMedium(1), null);
    });
    it("preserves the status and a message for other client errors", async function () {
        for (const [status, message] of [
            [400, "The media request is invalid."],
            [401, "Sign in to view this media."],
            [403, "Access to this media is restricted."],
            [422, "Could not load the media (HTTP 422)."],
            [429, "Too many requests. Try again later."],
        ]) {
            fetchStub.resolves({ ok: false, status });
            await assert.rejects(getMedium(1), error => error.status === status && error.message === message);
        }
    });
    it("insertMedium", async function () {
        fetchStub.returns(Promise.resolve({ ok: true, json: () => Promise.resolve({ id: 1, url: "https://5dworldmap.com/foobar.png", type: "image/png", categories: ["foo", "bar"], address: "foo", description: "foo bar baz", username: "foobar", location: { type: "Point", coordinates: [105.85271637244875, 21.028344772352863] }, collection: null, created_at: "1970-01-01T09:00:00Z" }) }));

        assert.equal(true, await insertMedium("dummy_token", "https://5dworldmap.com/foobar.png", "image/png", ["foo", "bar"], "foo bar baz", "foobar", new Location(105.85271637244875, 21.028344772352863, "foo"), null) instanceof Media);
    });
    it("updateMedium", async function () {
        fetchStub.returns(Promise.resolve({ ok: true, json: () => Promise.resolve({ id: 1, url: "https://5dworldmap.com/foobar.png", type: "image/png", categories: ["foo", "bar"], address: "foo", description: "foo bar baz", username: "foobar", location: { type: "Point", coordinates: [105.85271637244875, 21.028344772352863] }, collection: null, created_at: "1970-01-01T09:00:00Z" }) }));

        assert.equal(true, await updateMedium("dummy_token", 1, "https://5dworldmap.com/foobar.png", "image/png", ["foo", "bar"], "foo bar baz", "foobar", new Location(105.85271637244875, 21.028344772352863, "foo"), null) instanceof Media);
    });
    it("deleteMedium", async function () {
        fetchStub.returns(Promise.resolve({ ok: true, json: () => Promise.resolve({ id: 1, url: "https://5dworldmap.com/foobar.png", type: "image/png", categories: ["foo", "bar"], address: "foo", description: "foo bar baz", username: "foobar", location: { type: "Point", coordinates: [105.85271637244875, 21.028344772352863] }, collection: null, created_at: "1970-01-01T09:00:00Z" }) }));

        assert.equal(true, await deleteMedium("dummy_token", 1) instanceof Media);
    });
    it("treats 404 as missing when updating or deleting media", async function () {
        const json = sinon.stub();
        fetchStub.resolves({ ok: false, status: 404, json });

        assert.strictEqual(await updateMedium("dummy_token", 1, "https://example.com/file", "image/png", [], "", "foobar", new Location(1, 2), null), null);
        assert.strictEqual(await deleteMedium("dummy_token", 1), null);
        sinon.assert.notCalled(json);
    });
    it("keeps server failures distinct from missing media on updates and deletes", async function () {
        fetchStub.resolves({ ok: false, status: 500, statusText: "Internal Server Error" });

        await assert.rejects(updateMedium("dummy_token", 1, "https://example.com/file", "image/png", [], "", "foobar", new Location(1, 2), null), /Internal Server Error/);
        await assert.rejects(deleteMedium("dummy_token", 1), /Internal Server Error/);
    });
});
