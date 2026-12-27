// Runs inside the isolated US service with Libation's encrypted temporary profile.
// Reads emit only three validated numbers. Never serialize HTTP responses or errors.
using Dinah.Core.Security;
using AudibleApi;
using AudibleApi.Authorization;
using AudibleUtilities;
using LibationFileManager;
using Newtonsoft.Json.Linq;
using System.Globalization;
using System.Text.RegularExpressions;

static class Progress {
    const int Saved = 0, Conflict = 10, Unknown = 11, Mismatch = 12, Unconfirmed = 13;
    // Only fixed stage codes cross the service boundary. No HTTP bodies or URLs.
    static int failure = Unknown;
    static long Number(JToken? value) => value?.Type == JTokenType.Integer
        ? value.Value<long>() : throw new InvalidDataException();
    static void Require(bool ok) { if (!ok) throw new InvalidDataException(); }

    static long? Position(JObject result, string id, out long updated) {
        updated = 0;
        var rows = result["asin_last_position_heard_annots"] as JArray;
        Require(rows?.Count == 1 && (string?)rows[0]?["asin"] == id);
        var lph = rows![0]!["last_position_heard"]!;
        if ((string?)lph["status"] == "DoesNotExist" && lph["position_ms"] == null) return null;
        Require((string?)lph["status"] == "Exists");
        var when = (string?)lph["last_updated"] ?? "";
        Require(Regex.IsMatch(when, @"\A[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,7})?(?:Z|[+-][0-9]{2}:?[0-9]{2})?\z"));
        when = Regex.Replace(when, @"([+-][0-9]{2})([0-9]{2})\z", "$1:$2");
        Require(DateTimeOffset.TryParse(when, CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var parsed));
        updated = parsed.ToUnixTimeMilliseconds();
        long ms = Number(lph["position_ms"]);
        Require(ms >= 0 && updated > 0);
        return ms;
    }

    static async Task<int> Sync(string id, long ms, long since,
        Func<Task<JObject>> read, Func<Task<bool>> write, bool allowRewind = false) {
        failure = 24;
        var remote = await read();
        failure = 25;
        var current = Position(remote, id, out var changed);
        if (current == ms) return Saved;
        if ((!allowRewind && current > ms) || changed >= since) return Conflict;
        try {
            if (!await write()) return Unconfirmed;
            return Position(await read(), id, out _) == ms ? Saved : Unconfirmed;
        } catch { return Unconfirmed; }
    }

    static async Task<JObject> Get(Api api, string url) {
        using var response = await api.AdHocAuthenticatedGetAsync(url);
        response.EnsureSuccessStatusCode();
        using var input = new StringReader(await response.Content.ReadAsStringAsync());
        using var json = new Newtonsoft.Json.JsonTextReader(input) {
            DateParseHandling = Newtonsoft.Json.DateParseHandling.None, MaxDepth = 64 };
        return JObject.Load(json, new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
    }

    static Account LoadAccount() {
        Require(!string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("LIBATION_MASTER_KEY_FILE")));
        var store = IdentityTokenStorageWiring.ResolveSecretStore(Configuration.Instance);
        Require(store.IsAvailable);
        IdentityTokenStorage.Configure(TokenStorageMethod.Encrypted, new AesGcmSecretProtector(store));
        Require(IdentityTokenStorage.Protector != null &&
                AccountTokenStorage.GetAccountsAlignment(TokenStorageMethod.Encrypted, "AccountsSettings.json")
                == TokenStorageAlignment.AllMatch);
        Account account;
        using (var profile = new AccountsSettingsPersister("AccountsSettings.json"))
            account = profile.AccountsSettings.Accounts.Single();
        Require(account.LibraryScan && account.IdentityTokens != null);
        return account;
    }

    static string ResumeData(JObject response, string id, long duration) {
        Require(duration > 0 && duration < 100_000_000_000);
        var ms = Position(response, id, out var updated);
        if (ms == null) return $"0 {duration} 0";
        Require(ms < duration && updated < 100_000_000_000_000);
        return FormattableString.Invariant($"{ms} {duration} {updated}");
    }

    static async Task<int> Run(string line) {
        var fields = line.Split(' ');
        bool allowRewind = fields.Length == 5 && fields[0] == "SAVE";
        if (allowRewind) fields = fields[1..];
        bool reading = fields.Length == 2 && fields[0] == "READ";
        Require(reading || fields.Length == 4);
        var id = fields[reading ? 1 : 0];
        Require(Regex.IsMatch(id, @"\A[A-Z0-9]{10}\z"));
        long ms = 0, length = 0, since = 0;
        if (!reading) {
            ms = long.Parse(fields[1]);
            length = long.Parse(fields[2]);
            since = long.Parse(fields[3]);
            Require(ms > 0 && ms < length && length < 100_000_000_000 &&
                    since > 0 && since <= DateTimeOffset.UtcNow.ToUnixTimeMilliseconds());
        }
        failure = 20;
        var account = LoadAccount();
        failure = 21;
        var api = await EzApiCreator.GetApiAsync(account.Locale!, Path.GetFullPath("AccountsSettings.json"),
                                                 account.GetIdentityTokensJsonPath());
        failure = 22;
        var library = await Get(api, $"/1.0/library/{id}?response_groups=product_desc");
        if ((string?)library["item"]?["asin"] != id) return Mismatch;
        failure = 23;
        var metadata = await Get(api, $"/1.0/content/{id}/metadata?response_groups=chapter_info,content_reference&quality=High&drm_type=Adrm&chapter_titles_type=Tree");
        failure = 26;
        var content = metadata["content_metadata"]!;
        var reference = content["content_reference"]!;
        var acr = (string?)reference["acr"];
        var timing = content["chapter_info"]!;
        var duration = timing["runtime_length_ms"]?.Type is null or JTokenType.Null
            ? checked(Number(timing["runtime_length_sec"]) * 1000) : Number(timing["runtime_length_ms"]);
        if ((string?)reference["asin"] != id || string.IsNullOrWhiteSpace(acr) ||
            duration <= ms || duration >= 100_000_000_000) return Mismatch;
        if (reading) {
            failure = 24;
            var positions = await Get(api, $"/1.0/annotations/lastpositions?asins={id}");
            failure = 25;
            Console.WriteLine(ResumeData(positions, id, duration));
            return 0;
        }
        if (Math.Abs(duration-length) > Math.Min(5000, length/100)) return Mismatch;
        return await Sync(id, ms, since,
            () => Get(api, $"/1.0/annotations/lastpositions?asins={id}"),
            async () => {
                var body = new JObject { ["asin"]=id, ["acr"]=acr, ["position_ms"]=ms };
                using var response = await api.AdHocAuthenticatedRequestAsync(
                    $"/1.0/lastpositions/{id}", HttpMethod.Put, api.Client, body);
                return response.IsSuccessStatusCode;
            }, allowRewind);
    }

    public static async Task<int> Main(string[] args) {
        try {
            if (args is ["test"]) return await SelfTest();
            if (args is ["fixture"] && File.Exists("synthetic-test-only")) {
                var fake = LoadAccount();
                Require(fake.AccountId == "fixture@example.invalid");
                var reader = new IdentityPersister(Path.GetFullPath("AccountsSettings.json"),
                                                   fake.GetIdentityTokensJsonPath());
                Require(reader.Identity.RefreshToken is not null);
                return 0;
            }
            if (args.Length != 0) return Unknown;
            var line = Console.ReadLine();
            if (line == null || line.Length > 80) return Unknown;
            return await Run(line);
        } catch (HttpRequestException ex) when ((int?)ex.StatusCode is 401 or 403) {
            return 27;
        } catch (HttpRequestException ex) when ((int?)ex.StatusCode == 429) {
            return 28;
        } catch (HttpRequestException ex) when (ex.StatusCode == null) {
            return 29;
        } catch (TaskCanceledException) {
            return 30;
        } catch { return failure; }
    }

    static async Task<int> SelfTest() {
        const string id = "B000000001";
        var since = DateTimeOffset.Parse("2026-01-01T00:00:00Z").ToUnixTimeMilliseconds();
        foreach (var (start, delta, outcome) in new[] {
            (-1,-100,Saved), (10,-100,Saved), (120,-100,Saved),
            (130,-100,Conflict), (10,1,Conflict), (10,0,Conflict) }) {
            int writes = 0;
            Task<JObject> Read() {
                var position = writes == 0 ? start : 120;
                var lph = position < 0 ? new JObject { ["status"]="DoesNotExist" } :
                    new JObject { ["status"]="Exists", ["position_ms"]=position,
                        ["last_updated"]=DateTimeOffset.FromUnixTimeMilliseconds(since+delta).ToString("O") };
                return Task.FromResult(new JObject { ["asin_last_position_heard_annots"] =
                    new JArray(new JObject { ["asin"]=id, ["last_position_heard"]=lph }) });
            }
            var code = await Sync(id,120,since,Read,()=>Task.FromResult(++writes==1));
            Require(code == outcome && writes == (outcome == Saved && start != 120 ? 1 : 0));
        }
        // Audible also sends a space-separated timestamp without a zone (UTC).
        foreach (var when in new[] { "2025-12-31 23:59:59.900", "2025-12-31T23:59:59.9Z",
                                    "2026-01-01T00:59:59.900+0100", "2025-12-31T23:59:59.900+00:00" }) {
            var row = new JObject { ["status"]="Exists", ["position_ms"]=123, ["last_updated"]=when };
            var response = new JObject { ["asin_last_position_heard_annots"] = new JArray(
                new JObject { ["asin"]=id, ["last_position_heard"]=row }) };
            Require(ResumeData(response, id, 500) == $"123 500 {since-100}");
            try { ResumeData(response,id,100); return Unknown; } catch (InvalidDataException) { }
            try { ResumeData(response,"B000000002",500); return Unknown; } catch (InvalidDataException) { }
            Require(Position(response, id, out var stamp) == 123 && stamp == since-100);
            Require(await Sync(id,100,since,()=>Task.FromResult(response),
                ()=>Task.FromResult(true),true) == Unconfirmed); // stale readback, not a conflict
            Require(await Sync(id,100,since-101,()=>Task.FromResult(response),
                ()=>throw new Exception("unexpected write"),true) == Conflict);
            Require(await Sync(id,200,since-101,()=>Task.FromResult(response),
                ()=>throw new Exception("unexpected write")) == Conflict);
            row["last_updated"] = "2025-12-31";
            try { Position(response,id,out _); return Unknown; } catch (InvalidDataException) { }
        }
        // Never write after an ambiguous lookup, and never report success on HTTP alone.
        int attempts = 0;
        Task<bool> Write() { ++attempts; return Task.FromResult(true); }
        try {
            await Sync(id,120,since,()=>Task.FromResult(new JObject()),Write);
            return Unknown;
        } catch (InvalidDataException) { Require(attempts == 0); }
        var empty = new JObject { ["asin_last_position_heard_annots"] = new JArray(
            new JObject { ["asin"]=id, ["last_position_heard"]=new JObject { ["status"]="DoesNotExist" } }) };
        Require(ResumeData(empty,id,500) == "0 500 0");
        Require(await Sync(id,120,since,()=>Task.FromResult(empty),Write) == Unconfirmed && attempts == 1);
        return 0;
    }
}
