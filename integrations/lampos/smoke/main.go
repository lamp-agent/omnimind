// Command smoke exercises a LampOS checkout against a temporary OmniMind service.
// Run it from the LampOS source tree. It only dials the fixture on loopback.
package main

import (
	"bufio"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"github.com/lamp-agent/lampos/api"
	"github.com/lamp-agent/lampos/harness/tools/remote"
	"github.com/lamp-agent/lampos/pkg/fault"
	"github.com/lamp-agent/lampos/pkg/identity"
	"github.com/lamp-agent/lampos/pkg/plugin/extension"
)

const exampleOrigin = "https://knowledge.example.com"

type result struct {
	EvidenceID string `json:"evidence_id"`
	DocumentID string `json:"document_id"`
	Collection string
	Text       string
	Title      string
	Page       int
	Start      float64 `json:"start_seconds"`
	End        float64 `json:"end_seconds"`
}

type binding struct {
	TextID  string `json:"text_id"`
	MediaID string `json:"media_id"`
	Start   int
	End     int
}

func check(err error) {
	if err != nil {
		panic(err)
	}
}

func checkAttachment(call func(string, map[string]any) []byte, text, image result) {
	type neighbor struct {
		result
		Links   []string
		Binding binding
	}
	for _, pair := range [][2]result{{text, image}, {image, text}} {
		var response struct {
			Evidence result
			Related  []neighbor
		}
		args := map[string]any{"evidence_id": pair[0].EvidenceID, "related_limit": 1}
		check(json.Unmarshal(call("evidence", args), &response))
		if response.Evidence != pair[0] || len(response.Related) != 1 || response.Related[0].result != pair[1] {
			panic("wrong attachment reference")
		}
		ref := response.Related[0]
		b := ref.Binding
		chars := []rune(text.Text)
		if len(ref.Links) != 1 || ref.Links[0] != "attachment" || b.TextID != text.EvidenceID ||
			b.MediaID != image.EvidenceID || b.Start < 0 || b.End > len(chars) ||
			b.Start >= b.End || string(chars[b.Start:b.End]) != "SKU-209" {
			panic("wrong attachment range")
		}
	}
	fmt.Println("PASS explicit binding resolved both ways with the original text range")
}

func checkDocumentAttachment(call func(string, map[string]any) []byte) {
	var response struct {
		Hits        []result
		Attachments []struct {
			result
			Binding    binding
			SeedID     string `json:"seed_id"`
			AnchorText string `json:"anchor_text"`
			AnchorPos  int    `json:"anchor_pos"`
		}
	}
	query := map[string]any{"query": "Quartz exhibition", "limit": 1, "attachment_limit": 1}
	check(json.Unmarshal(call("search", query), &response))
	if len(response.Hits) != 1 || len(response.Attachments) != 1 {
		panic("expected a guide and its linked image")
	}
	seed, image := response.Hits[0], response.Attachments[0]
	b := image.Binding
	if seed.EvidenceID != image.SeedID || b.TextID == seed.EvidenceID ||
		image.Title != "Marine.png" || b.MediaID != image.EvidenceID ||
		image.AnchorPos != 1 || image.AnchorText != "北厅" || image.Collection != "published-manuals" {
		panic("wrong attachment or seed")
	}
	var read struct{ Evidence result }
	check(json.Unmarshal(call("evidence", map[string]any{"evidence_id": b.TextID, "offset": b.Start}), &read))
	if read.Evidence.DocumentID != seed.DocumentID || read.Evidence.Text != image.AnchorText ||
		b.End-b.Start != len([]rune(image.AnchorText)) {
		panic("attachment quote did not resolve in the same document")
	}
	fmt.Println("PASS document search found the image bound to a later passage and verified its quote")
}

func checkManualReview(call func(string, map[string]any) []byte, manual result) {
	tags := []string{"model:Maple"}
	var found struct {
		Hits []struct {
			result
			Quote string
		}
		Truncated bool
	}
	args := map[string]any{"code": "SKU-209", "required_tags": tags}
	check(json.Unmarshal(call("lookup", args), &found))
	if found.Truncated || len(found.Hits) != 1 || found.Hits[0].EvidenceID != manual.EvidenceID ||
		!strings.Contains(found.Hits[0].Quote, "SKU: SKU-209") {
		panic("wrong product code lookup")
	}
	fmt.Println("PASS exact product code and tag resolved to the same manual")

	var review struct {
		Status    string
		Citations []struct {
			result
			Value string
		}
	}
	check(json.Unmarshal(call("review", map[string]any{
		"evidence_ids": []string{found.Hits[0].EvidenceID}, "required_tags": tags,
		"field": "SKU", "code": "SKU-209", "expected": "SKU-209",
	}), &review))
	if review.Status != "matched" || len(review.Citations) != 1 ||
		review.Citations[0].EvidenceID != manual.EvidenceID || review.Citations[0].Value != "SKU-209" {
		panic("wrong manual field or citation")
	}
	fmt.Println("PASS field check matched the SKU and cited the selected evidence")
}

func checkFaultCodes(call func(string, map[string]any) []byte) {
	tags := []string{"model:Maple", "v2"}
	var found struct {
		Hits []struct {
			result
			Quote string
		}
		Truncated bool
	}
	args := map[string]any{"code": "E17", "required_tags": tags, "collection": "published-manuals"}
	check(json.Unmarshal(call("lookup", args), &found))
	if found.Truncated || len(found.Hits) != 1 || found.Hits[0].EvidenceID == "" {
		panic("expected a single troubleshooting guide")
	}
	hit := found.Hits[0]
	args["evidence_ids"] = []string{hit.EvidenceID}
	args["field"] = "处理办法"
	args["expected"] = "复位"
	var absent struct {
		Status    string
		Missing   []string `json:"missing_ids"`
		Citations []json.RawMessage
	}
	check(json.Unmarshal(call("review", args), &absent))
	if absent.Status != "insufficient" || len(absent.Citations) != 0 ||
		len(absent.Missing) != 1 || absent.Missing[0] != hit.EvidenceID {
		panic("E17 used the remedy belonging to a different entry")
	}

	args["code"] = "e18"
	var present struct {
		Status    string
		Citations []struct {
			result
			Code       string
			CodeStart  int `json:"code_start"`
			CodeEnd    int `json:"code_end"`
			Quote      string
			QuoteStart int `json:"quote_start"`
			QuoteEnd   int `json:"quote_end"`
		}
	}
	check(json.Unmarshal(call("review", args), &present))
	if present.Status != "matched" || len(present.Citations) != 1 {
		panic("missing E18 remedy")
	}
	row := present.Citations[0]
	text := []rune(hit.Quote)
	if row.EvidenceID != hit.EvidenceID || row.Code != "E18" || row.Quote != "处理办法: 复位" ||
		row.CodeStart < 0 || row.CodeStart >= row.CodeEnd || row.CodeEnd > row.QuoteStart ||
		row.QuoteStart >= row.QuoteEnd || row.QuoteEnd > len(text) ||
		string(text[row.CodeStart:row.CodeEnd]) != row.Code || string(text[row.QuoteStart:row.QuoteEnd]) != row.Quote {
		panic("wrong fault code or field location")
	}
	fmt.Println("PASS E17 stayed unresolved and E18 cited the right code and remedy in the same passage")
}

func checkPages(call func(string, map[string]any) []byte, manual result) {
	var response struct {
		Hits []struct {
			result
			Ranks   []*int `json:"page_ranks"`
			Indexed int    `json:"page_views_indexed"`
			Count   int    `json:"page_count"`
		}
	}
	args := map[string]any{"query": "pavilion", "group_by": "page"}
	check(json.Unmarshal(call("search", args), &response))
	if len(response.Hits) != 2 || response.Hits[0].Page == response.Hits[1].Page ||
		response.Hits[0].DocumentID != response.Hits[1].DocumentID {
		panic("expected distinct pages of the same PDF")
	}
	for _, hit := range response.Hits {
		if hit.Collection != "published-manuals" || hit.Title != "floor-plan.pdf" ||
			hit.Indexed != 2 || hit.Count != 2 || len(hit.Ranks) != 3 || hit.Ranks[2] == nil ||
			hit.Page < 1 || hit.Page > 2 || hit.Text != []string{"West pavilion", "North pavilion"}[hit.Page-1] {
			panic("unexpected page citation or index coverage")
		}
		var read struct{ Evidence result }
		check(json.Unmarshal(call("evidence", map[string]any{"evidence_id": hit.EvidenceID}), &read))
		if read.Evidence != hit.result {
			panic("page evidence did not resolve")
		}
	}
	fmt.Println("PASS two authorized PDF pages retained the indexed ranks and original passage IDs")

	seed, target := response.Hits[0], response.Hits[1]
	var followUp struct{ Hits []result }
	args = map[string]any{"query": target.Text, "context_ids": []string{seed.EvidenceID}, "limit": 1}
	check(json.Unmarshal(call("search", args), &followUp))
	if len(followUp.Hits) != 1 || followUp.Hits[0] != target.result {
		panic("follow-up did not find the other page of the selected PDF")
	}
	fmt.Println("PASS one source citation located a different passage in the same current PDF")

	var expanded struct {
		Hits []struct {
			result
			ContextRank json.RawMessage `json:"context_rank"`
			GlobalRank  int             `json:"global_rank"`
		}
	}
	args["query"] = "Maple product version SKU-209"
	args["include_other_sources"] = true
	check(json.Unmarshal(call("search", args), &expanded))
	if len(expanded.Hits) != 1 || expanded.Hits[0].result != manual ||
		expanded.Hits[0].GlobalRank != 1 || string(expanded.Hits[0].ContextRank) != "null" {
		panic("expanded follow-up lost the authorized manual or its ranking")
	}
	fmt.Println("PASS explicit expansion located the authorized manual outside the selected PDF")
}

func checkHistory(call func(string, map[string]any) []byte, manual result) {
	type ranked struct {
		result
		QuestionRank int             `json:"question_rank"`
		HistoryRank  json.RawMessage `json:"history_rank"`
	}
	var short, full struct{ Hits []ranked }
	args := map[string]any{"query": "pavilion", "prior_questions": []string{"Maple product version SKU-209"}, "limit": 2}
	check(json.Unmarshal(call("search", args), &short))
	args["limit"] = 10
	check(json.Unmarshal(call("search", args), &full))
	if len(short.Hits) != 2 || len(full.Hits) < 3 {
		panic("expected two current results and an additional history match")
	}
	for i, hit := range short.Hits {
		if hit.QuestionRank != i+1 || string(hit.HistoryRank) != "null" ||
			hit.result != full.Hits[i].result || full.Hits[i].QuestionRank != i+1 {
			panic("prior questions displaced a leading current result")
		}
	}
	seen := map[string]bool{}
	found := false
	for _, hit := range full.Hits {
		if hit.EvidenceID == "" || seen[hit.EvidenceID] || hit.Collection != "published-manuals" {
			panic("unexpected or duplicate history citation")
		}
		seen[hit.EvidenceID] = true
		if hit.result == manual {
			var rank int
			check(json.Unmarshal(hit.HistoryRank, &rank))
			found = rank > 0
		}
	}
	if !found {
		panic("prior questions lost the authorized manual or its ranking")
	}
	fmt.Println("PASS prior questions preserved both current leaders and added a ranked authorized manual")
}

type signedCall func(string, map[string]any) (json.RawMessage, error)

func (send signedCall) call(name string, args map[string]any) []byte {
	data, err := send(name, args)
	check(err)
	return data
}

func (send signedCall) denied(name string, args map[string]any) {
	data, err := send(name, args)
	if err == nil || fault.Classify(err).Category() != fault.PolicyViolation || len(data) != 0 {
		panic("expected a policy denial without data for " + name)
	}
}

type decisionCitation struct {
	result
	Code, Quote, Value string
	Scope              map[string]struct{ Value string }
}

func (send signedCall) decide(name string, args map[string]any, reason, answer string) []decisionCitation {
	var reply struct {
		Status, Reason string
		Answer         *string
		Citations      []decisionCitation
		Candidates     []result
	}
	check(json.Unmarshal(send.call(name, args), &reply))
	status, count := "insufficient", 0
	switch reason {
	case "consistent":
		status, count = reason, 1
	case "conflict":
		status, count = reason, 2
	}
	if reply.Status != status || reply.Reason != reason || reply.Answer == nil ||
		*reply.Answer != answer || len(reply.Citations) != count {
		panic("unexpected " + name + " result for " + reason)
	}
	for _, c := range reply.Citations {
		if c.Collection != "published-decisions" || c.EvidenceID == "" || c.DocumentID == "" ||
			c.Value == "" || !strings.Contains(c.Quote, c.Value) || (count == 1 && c.Value != answer) {
			panic("invalid decision citation")
		}
	}
	if count == 2 && reply.Citations[0].Value == reply.Citations[1].Value {
		panic("expected two distinct conflicting values")
	}
	for _, candidate := range reply.Candidates {
		if candidate.Collection != "published-decisions" || candidate.EvidenceID == "" {
			panic("unexpected policy candidate")
		}
	}
	return reply.Citations
}

func checkDecisions(legacy, explicit signedCall) {
	ticket := func(version, code string) map[string]any {
		return map[string]any{"question": "Finch " + version + " " + code + " 怎么处理？"}
	}
	policy := func(code, day string) map[string]any {
		return map[string]any{"code": code, "department": "售后", "on": "2028-" + day, "field": "时限"}
	}
	for name, args := range map[string]map[string]any{"ticket": ticket("v4", "XR9"), "policy": policy("P-14", "02-29")} {
		legacy.denied(name, args)
		args["collection"] = "internal"
		explicit.denied(name, args)
	}
	explicit.denied("search", map[string]any{"query": "XR9"})
	fmt.Println("PASS ticket and policy required an explicit grant and respected its collection")

	for version, value := range map[string]string{"v3": "复位", "v4": "等待"} {
		c := explicit.decide("ticket", ticket(version, "XR9"), "consistent", value)[0]
		if c.Code != "XR9" || c.Scope["model"].Value != "Finch" || c.Scope["version"].Value != version {
			panic("ticket lost its product or firmware citation")
		}
	}
	fmt.Println("PASS the same ticket code returned distinct cited remedies for two firmware versions")
	explicit.decide("ticket", ticket("v4", "XR8"), "conflict", "")
	explicit.decide("ticket", ticket("v4", "XR7"), "truncated", "")
	fmt.Println("PASS conflicting remedies and seven matching manuals produced no ticket answer")

	before := explicit.decide("policy", policy("P-14", "02-28"), "consistent", "1 天")[0]
	after := explicit.decide("policy", policy("P-14", "02-29"), "consistent", "2 天")[0]
	if before.Scope["department"].Value != "售后" || after.Scope["department"].Value != "售后" ||
		before.Scope["expires_on"].Value != "2028-02-29" || after.Scope["effective_from"].Value != "2028-02-29" {
		panic("wrong policy department or date boundary")
	}
	fmt.Println("PASS the policy retained the department and switched on the cited leap-day boundary")
	explicit.decide("policy", policy("P-14", "03-31"), "conflict", "")
	explicit.decide("policy", policy("P-14", "04-01"), "not_applicable", "")
	explicit.decide("policy", policy("P-15", "02-29"), "truncated", "")
	fmt.Println("PASS conflicting, expired and excessive policy records produced no answer")
}

func checkQuotes(legacy, explicit signedCall) {
	const phrase = "请打开北门"
	legacy.denied("quotes", map[string]any{"phrase": phrase})
	explicit.denied("quotes", map[string]any{"phrase": phrase, "collection": "private-subtitles"})
	fmt.Println("PASS the default grant denied quotes and the subtitle grant denied the private collection")

	type cue struct {
		EvidenceID         string `json:"evidence_id"`
		DocumentID         string `json:"document_id"`
		Collection, Title  string
		Voice, Quote       string
		Channel, Precision string
		Version            int
		Start, End         float64
		Clipped            bool
	}
	locate := func(args map[string]any, count int) []cue {
		var reply struct {
			Status    string
			Hits      []cue
			Truncated *bool
		}
		check(json.Unmarshal(explicit.call("quotes", args), &reply))
		status := "located"
		if count == 0 {
			status = "insufficient"
		}
		if reply.Status != status || reply.Hits == nil || len(reply.Hits) != count ||
			reply.Truncated == nil || *reply.Truncated {
			panic("unexpected subtitle quote results")
		}
		return reply.Hits
	}

	hits := locate(map[string]any{"phrase": phrase}, 2)
	if hits[0].EvidenceID == hits[1].EvidenceID || hits[0].DocumentID != hits[1].DocumentID {
		panic("expected distinct cues in the same subtitle revision")
	}
	spans := map[string][2]float64{"林老师": {1.25, 2.75}, "林老师助教": {3.5, 5}}
	for _, hit := range hits {
		span, ok := spans[hit.Voice]
		if !ok || hit.Start != span[0] || hit.End != span[1] || hit.Clipped ||
			hit.Channel != "subtitle" || hit.Precision != "cue" || hit.Quote != phrase ||
			hit.Collection != "published-subtitles" || hit.Title != "drill.vtt" ||
			hit.Version != 2 || hit.DocumentID == "" || hit.EvidenceID == "" {
			panic("wrong WebVTT label, interval or revision")
		}
		delete(spans, hit.Voice)
		selected := locate(map[string]any{"phrase": phrase, "voice": hit.Voice, "limit": 1}, 1)
		if selected[0] != hit {
			panic("voice filter changed the original subtitle citation")
		}
		var read struct {
			Evidence struct {
				result
				Version int
				Current bool `json:"is_current"`
			}
		}
		check(json.Unmarshal(explicit.call("evidence", map[string]any{"evidence_id": hit.EvidenceID}), &read))
		row := read.Evidence
		if row.EvidenceID != hit.EvidenceID || row.DocumentID != hit.DocumentID ||
			row.Collection != hit.Collection || row.Title != hit.Title || !row.Current ||
			row.Version != hit.Version || row.Start != hit.Start || row.End != hit.End ||
			row.Text != hit.Quote+"。" {
			panic("subtitle evidence did not reopen the original cue")
		}
	}
	fmt.Println("PASS two WebVTT labels resolved the same phrase to distinct times and reopened both version 2 citations")

	plain := locate(map[string]any{"phrase": "请关闭北门"}, 1)[0]
	if plain.Voice != "" || plain.Quote != "请关闭北门" {
		panic("unlabelled cue acquired a voice")
	}
	locate(map[string]any{"phrase": "请关闭北门", "voice": "林老师"}, 0)
	locate(map[string]any{"phrase": phrase, "voice": "林"}, 0)
	locate(map[string]any{"phrase": phrase, "channel": "speech"}, 0)
	locate(map[string]any{"phrase": "请打开南门"}, 0)
	fmt.Println("PASS unlabelled text, partial names, speech and retired captions supplied no unsupported quotes")
}

type sharedFixture struct {
	Port              int
	Current, Previous string
}

func checkShared(call func(string, map[string]any) []byte, fixture *sharedFixture) {
	var found struct {
		Hits      []result
		Truncated *bool
	}
	check(json.Unmarshal(call("lookup", map[string]any{"code": "ALD-77"}), &found))
	if found.Truncated == nil || *found.Truncated || len(found.Hits) != 1 ||
		found.Hits[0].EvidenceID != fixture.Current {
		panic("expected only the current shared revision")
	}

	var previousDoc string
	for i, id := range []string{fixture.Previous, fixture.Current} {
		var read struct {
			Evidence struct {
				result
				Version   int
				Current   *bool `json:"is_current"`
				Truncated *bool
			}
		}
		check(json.Unmarshal(call("evidence", map[string]any{"evidence_id": id}), &read))
		row := read.Evidence
		text := "ALD-77\nOpening time: " + []string{"10:00", "11:00"}[i]
		if row.EvidenceID != id || row.Collection != "published-manuals" ||
			row.DocumentID == "" || row.DocumentID == previousDoc || row.Version != i+1 ||
			row.Current == nil || *row.Current != (i == 1) ||
			row.Truncated == nil || *row.Truncated || row.Text != text {
			panic("wrong shared evidence revision or passage")
		}
		if i == 1 && row.DocumentID != found.Hits[0].DocumentID {
			panic("shared lookup and evidence refer to different documents")
		}
		previousDoc = row.DocumentID
	}
	fmt.Println("PASS signed lookup found only the current revision and both shared evidence IDs reopened with their original text and versions")
}

// Send test-only material over an anonymous pipe. The first line gives the
// loopback port and, in shared mode, the two evidence IDs. EOF requests shutdown.
func start(ctx context.Context, python, dir string, jwks json.RawMessage, mac string, shared *sharedFixture) (origin string, finish func()) {
	args := []string{"-I", filepath.Join(dir, "smoke", "serve.py")}
	if shared != nil {
		args = append(args, "--shared")
	}
	server := exec.CommandContext(ctx, python, args...)
	server.Stderr = os.Stderr
	for _, env := range os.Environ() {
		upper := strings.ToUpper(env)
		if !strings.HasPrefix(upper, "OMNIMIND_") && !strings.HasPrefix(upper, "LAMP_") {
			server.Env = append(server.Env, env)
		}
	}
	input, err := server.StdinPipe()
	check(err)
	output, err := server.StdoutPipe()
	check(err)
	check(server.Start())
	// Startup can fail before main receives the normal shutdown callback.
	defer func() {
		if finish == nil {
			input.Close()
			output.Close()
			timer := time.AfterFunc(3*time.Second, func() { server.Process.Kill() })
			defer timer.Stop()
			server.Wait()
		}
	}()
	check(json.NewEncoder(input).Encode(map[string]any{"jwks": jwks, "mac": mac}))
	line, err := bufio.NewReader(io.LimitReader(output, 4096)).ReadString('\n')
	check(err)
	var port int
	if shared == nil {
		port, err = strconv.Atoi(strings.TrimSpace(line))
		check(err)
	} else {
		if json.Unmarshal([]byte(line), shared) != nil || shared.Current == shared.Previous {
			panic("invalid shared fixture response")
		}
		for _, id := range []string{shared.Current, shared.Previous} {
			if raw, err := hex.DecodeString(id); err != nil || len(raw) != 16 {
				panic("invalid shared evidence ID")
			}
		}
		port = shared.Port
	}
	if port < 1 || port > 65535 {
		panic("invalid loopback port")
	}
	return fmt.Sprintf("http://127.0.0.1:%d", port), func() {
		input.Close()
		check(server.Wait())
	}
}

func main() {
	log.SetFlags(0)
	timeout := 90 * time.Second
	var shared *sharedFixture
	if len(os.Args) == 4 && os.Args[3] == "--shared" {
		shared = &sharedFixture{}
		timeout = 240 * time.Second
	} else if len(os.Args) != 3 {
		log.Fatal("usage: smoke <OmniMind Python interpreter> <integrations/lampos directory> [--shared]")
	}
	dir, err := filepath.Abs(os.Args[2])
	check(err)
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()

	// A throwaway issuer and a generated MAC key belong to this test only.
	pub, priv, err := ed25519.GenerateKey(rand.Reader)
	check(err)
	jwks, err := json.Marshal(map[string]any{"keys": []map[string]string{{
		"iss": "spiffe://lamp/svc/runtime", "kid": "synthetic-runtime", "crv": "Ed25519", "kty": "OKP",
		"x": base64.RawURLEncoding.EncodeToString(pub),
	}}})
	check(err)
	runtime, err := identity.NewAuthority(identity.Runtime, "synthetic-runtime", priv, jwks)
	check(err)
	random := make([]byte, 32)
	_, err = io.ReadFull(rand.Reader, random)
	check(err)
	mac := hex.EncodeToString(random)
	base, finish := start(ctx, os.Args[1], dir, jwks, mac, shared)
	defer finish()

	data, err := os.ReadFile(filepath.Join(dir, "lamp-extension.yaml"))
	check(err)
	manifest, err := extension.Parse([]byte(strings.ReplaceAll(string(data), exampleOrigin, base)))
	check(err)
	specs := map[string]api.RemoteToolSpec{}
	var endpoints, scopes []string
	for _, tool := range manifest.Tools {
		endpoint, err := remote.Endpoint(tool.RemoteToolSpec)
		check(err)
		if !strings.HasPrefix(endpoint, base+"/integrations/lampos/") || tool.SideEffectClass != api.ReadOnly {
			panic("expected a read-only loopback tool in the example manifest")
		}
		endpoints = append(endpoints, endpoint)
		scopes = append(scopes, "tool:"+tool.Name)
		specs[tool.Name] = tool.RemoteToolSpec
	}
	if manifest.Version != "1.13.0" || len(specs) != 9 {
		panic("expected the nine tools in version 1.13.0")
	}
	bridge, err := remote.New(remote.Config{AllowedEndpoints: endpoints, ResolveSecret: func(dest, ref string) (string, bool) {
		return mac, ref == "OMNIMIND"
	}})
	check(err)
	defer bridge.Close()

	// Give every runtime the full manifest. The Python bridge must still
	// enforce each Agent's own tool and collection grant.
	owner := api.Scope{TenantID: "app.support", UserID: "customer-42"}
	speaker := api.Participant{ActorID: owner.UserID, ActorType: "HUMAN", DisplayName: "Synthetic"}
	ctx = api.WithInitiatingParticipant(ctx, speaker)
	bind := func(agent string) (signedCall, context.CancelFunc) {
		spec := identity.DelegationSpec{
			AgentID: agent, AgentVersion: 1, SessionID: "session-" + agent,
			RunID: "run-" + agent, DotID: "test-dot", Scopes: scopes, LeaseEpoch: 1,
		}
		parent, err := identity.AgentRootGrant(owner, spec.DotID, spec.SessionID, spec.AgentID, spec.AgentVersion, scopes, 0)
		check(err)
		active, done, err := runtime.BindAgentPassport(ctx, parent, spec, func(c context.Context, target api.Scope, act identity.Actor) error {
			if target != owner || act.SessionID != spec.SessionID || act.RunID != spec.RunID ||
				act.DotID != spec.DotID || act.LeaseEpoch != spec.LeaseEpoch || act.AgentID != spec.AgentID || act.AgentVersion != spec.AgentVersion {
				return api.ErrForbidden
			}
			return c.Err()
		})
		check(err)
		sequence := 0
		return func(name string, body map[string]any) (json.RawMessage, error) {
			sequence++
			tool := specs["omnimind_"+name]
			audience, err := remote.Endpoint(tool)
			check(err)
			token, err := runtime.MintRemotePassport(active, owner, spec.SessionID, "support", spec.AgentID, spec.AgentVersion, tool.Name, audience)
			check(err)
			raw, err := json.Marshal(body)
			check(err)
			key := api.ToolIdempotencyKey(spec.RunID, sequence, "reading")
			return bridge.Invoke(active, tool, raw, token, key)
		}, done
	}
	legacy, done := bind("manual-expert")
	defer done()
	call := legacy.call
	if shared != nil {
		checkShared(call, shared)
		return
	}
	search := func(body map[string]any) result {
		var response struct{ Hits []result }
		check(json.Unmarshal(call("search", body), &response))
		if len(response.Hits) == 0 {
			panic("no results")
		}
		for _, hit := range response.Hits {
			if hit.Collection != "published-manuals" || hit.EvidenceID == "" || hit.DocumentID == "" {
				panic("unexpected projection")
			}
		}
		return response.Hits[0]
	}
	hit := search(map[string]any{"query": "Maple", "modalities": []string{"text"}})
	if !strings.Contains(hit.Text, "SKU-209") {
		panic("unexpected manual")
	}
	fmt.Println("PASS manual found in the permitted collection")

	var ev struct{ Evidence result }
	check(json.Unmarshal(call("evidence", map[string]any{"evidence_id": hit.EvidenceID}), &ev))
	if ev.Evidence.EvidenceID != hit.EvidenceID || ev.Evidence.Text != hit.Text {
		panic("wrong evidence")
	}
	fmt.Println("PASS evidence expansion preserved the ID and manual text")
	checkManualReview(call, hit)
	checkFaultCodes(call)

	red := search(map[string]any{"query": "Sunrise", "modalities": []string{"image"}})
	if red.Title != "Sunrise.png" {
		panic("title reference missing")
	}
	related := search(map[string]any{"evidence_id": red.EvidenceID, "modalities": []string{"image"}})
	if related.Title != "Crimson.png" || related.EvidenceID == red.EvidenceID {
		panic("wrong image neighbor")
	}
	fmt.Println("PASS similar-image search ranked the second red image above blue")
	checkAttachment(call, hit, red)
	checkDocumentAttachment(call)
	checkPages(call, hit)
	checkHistory(call, hit)

	var ordered struct {
		Pairs []struct {
			First, Then result
			Gap         float64
		}
	}
	check(json.Unmarshal(call("sequence", map[string]any{"first": "red", "then": "blue", "max_gap": 0.5}), &ordered))
	if len(ordered.Pairs) != 1 {
		panic("expected a single authorized sequence")
	}
	pair := ordered.Pairs[0]
	if pair.First.DocumentID == "" || pair.First.DocumentID != pair.Then.DocumentID || pair.First.End > pair.Then.Start || pair.Then.Start != 3 || pair.Gap != 0 || pair.First.EvidenceID == pair.Then.EvidenceID {
		panic("wrong time order")
	}
	for _, clip := range []result{pair.First, pair.Then} {
		var read struct{ Evidence result }
		check(json.Unmarshal(call("evidence", map[string]any{"evidence_id": clip.EvidenceID}), &read))
		if read.Evidence != clip || clip.Collection != "published-manuals" || clip.Title != "events.avi" || clip.End <= clip.Start {
			panic("unexpected sequence evidence")
		}
	}
	fmt.Println("PASS ordered video events and both original time ranges verified")

	// The fixture has two matching windows in one authorized video.
	videoHits := func(group string) []result {
		body := map[string]any{"query": "events.avi", "modalities": []string{"video"}}
		if group != "" {
			body["group_by"] = group
		}
		var response struct{ Hits []result }
		check(json.Unmarshal(call("search", body), &response))
		return response.Hits
	}
	defaultHits, byEvidence, byDocument := videoHits(""), videoHits("evidence"), videoHits("document")
	if len(defaultHits) != 2 || len(byEvidence) != 2 || len(byDocument) != 1 ||
		defaultHits[0] != byEvidence[0] || defaultHits[1] != byEvidence[1] ||
		byDocument[0].DocumentID != pair.First.DocumentID || byDocument[0] != defaultHits[0] || byDocument[0].Collection != "published-manuals" {
		panic("document grouping changed the evidence reference")
	}
	var clip struct{ Evidence result }
	check(json.Unmarshal(call("evidence", map[string]any{"evidence_id": byDocument[0].EvidenceID}), &clip))
	if clip.Evidence != byDocument[0] {
		panic("grouped evidence did not resolve")
	}
	fmt.Println("PASS document grouping kept the best matching video window and its citation")

	var candidates struct {
		Moments []struct {
			DocumentID        string `json:"document_id"`
			Start, End, Score float64
			Segments          []result
		}
	}
	check(json.Unmarshal(call("moments", map[string]any{"query": "red then blue"}), &candidates))
	if len(candidates.Moments) != 1 {
		panic("expected one authorized moment")
	}
	moment := candidates.Moments[0]
	if moment.DocumentID != pair.First.DocumentID || moment.Score <= 0 ||
		moment.Start != pair.First.Start || moment.End != pair.Then.End ||
		len(moment.Segments) != 2 || moment.Segments[0] != pair.First || moment.Segments[1] != pair.Then {
		panic("moment lost its original time span or supporting evidence")
	}
	fmt.Println("PASS moment candidate retained the original span and both evidence IDs")

	explicit, release := bind("decision-expert")
	defer release()
	checkDecisions(legacy, explicit)
	subtitles, stop := bind("subtitle-expert")
	defer stop()
	checkQuotes(legacy, subtitles)
}
