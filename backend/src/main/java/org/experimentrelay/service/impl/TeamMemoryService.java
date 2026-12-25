package org.experimentrelay.service.impl;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Set;
import org.experimentrelay.pojo.DiagnosisTypes.State;
import org.experimentrelay.service.DiagnosisService;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Optional;
import org.experimentrelay.client.TamClient;
import org.experimentrelay.exception.RelayException;
import org.experimentrelay.mapper.DiagnosisMapper;
import org.experimentrelay.mapper.DiagnosisMapper.MemorySource;
import org.experimentrelay.mapper.DiagnosisMapper.Publication;
import org.experimentrelay.service.RelayService;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class TeamMemoryService {
    public record Entry(MemorySource source, String summary, String evidenceUrl, String pageUrl) {
        static Entry of(MemorySource source, String text) {
            return new Entry(source, text, "/api/experiments/" + source.experimentId() + "/diagnoses/" + source.runId(),
                    "/?experiment=" + source.experimentId() + "&diagnosis=" + source.runId());
        }
    }
    private final ObjectMapper json;
    private final DiagnosisService diagnosis;

    private final RelayService relay;
    private final DiagnosisMapper mapper;
    private final TamClient tam;

    public TeamMemoryService(RelayService relay, DiagnosisMapper mapper, TamClient tam,
                             ObjectMapper json, DiagnosisService diagnosis) {
        this.json = json;
        this.diagnosis = diagnosis;
        this.relay = relay;
        this.mapper = mapper;
        this.tam = tam;
    }

    @Transactional
    public Entry publish(String actor, String experimentId, String runId, String summary) {
        var experiment = relay.experiment(actor, experimentId);
        if (!experiment.owner().equals(actor))
            throw new RelayException(HttpStatus.FORBIDDEN, "owner_required", "只有实验拥有者可发布团队复盘。");
        mapper.get(experimentId, runId).orElseThrow(() -> RelayException.notFound("diagnosis_not_found", "排查不存在。"));
        // Serialize concurrent publications for this immutable confirmation, including retries after a lost reply.
        mapper.lockConfirmed(runId).orElseThrow(() ->
                RelayException.conflict("memory_requires_confirmation", "请先确认并保存排查。"));
        MemorySource source = mapper.visibleMemorySource(actor, experimentId, runId).orElseThrow();
        String text = summary.strip();
        var recorded = mapper.lockPublication(runId);
        if (recorded.isPresent()) {
            if (!text.equals(recorded.get().summary())) throw alreadyPublished();
            return Entry.of(source, text);
        }
        // Recover the remote write if the process stopped before its local receipt was committed.
        var existing = tam.read(experimentId, runId);
        String messageId;
        if (existing.isEmpty()) {
            messageId = tam.add(experimentId, runId, text);
        } else {
            var first = existing.getFirst();
            if (!runId.equals(first.runId()) || !text.equals(first.content())) throw alreadyPublished();
            messageId = first.id();
        }
        mapper.recordPublication(new Publication(runId, messageId, text));
        return Entry.of(source, text);
    }

    private RelayException alreadyPublished() {
        return RelayException.conflict("memory_already_published", "这次排查已有已发布复盘，请查看原记录。");
    }

    public Optional<Entry> published(String actor, String experimentId, String runId) {
        var source = mapper.visibleMemorySource(actor, experimentId, runId).orElseThrow(() ->
                RelayException.notFound("diagnosis_not_found", "未找到可查看的已确认排查。"));
        return mapper.publication(runId).map(pub -> Entry.of(source, pub.summary()));
    }

    public record Match(Entry entry, String reason) {}
    public record Related(int revision, String state, boolean partial, String terms, List<Match> matches) {}
    public record Manual(List<Entry> entries, boolean partial) {}
    private record Ranked(Match match, int weight, double score) {}
    private record Matches(List<Match> matches, boolean partial) {}
    private record Key(String experimentId, String messageId) {}

    public Manual search(String actor, String query) {
        var found = find(actor, TeamMemoryMatcher.manual(query), null);
        return new Manual(found.matches().stream().map(Match::entry).toList(), found.partial());
    }

    public Related related(String actor, String experimentId, String runId, String context) {
        var view = diagnosis.get(actor, experimentId, runId);
        var result = view.result();
        if (view.stale() || result.status() != State.ISSUE_FOUND)
            return new Related(result.revision(), "SKIPPED", false, "", List.of());
        var query = TeamMemoryMatcher.from(result.findings(), context);
        if (query.isEmpty()) return new Related(result.revision(), "NEEDS_CONTEXT", false, "", List.of());
        var found = find(actor, query.get(), runId);
        // A source may have been revoked, or this experiment may have changed during remote I/O.
        if (relay.experiment(actor, experimentId).materialVersion() != result.materialVersion())
            return new Related(result.revision(), "SKIPPED", false, "", List.of());
        if (query.get().generic() && (found.matches().size() > 1 || found.partial()))
            return new Related(result.revision(), "NEEDS_CONTEXT", found.partial(), query.get().text(), List.of());
        return new Related(result.revision(), found.matches().isEmpty() ? "EMPTY" : "MATCHED",
                found.partial(), query.get().text(), found.matches());
    }

    private Matches find(String actor, TeamMemoryMatcher.Query query, String excludeRun) {
        int limit = query.automatic() ? 24 : Integer.MAX_VALUE;
        var scopes = mapper.visiblePublishedExperiments(actor, query.automatic() ? limit + 1 : limit);
        boolean limited = scopes.size() > limit;
        var response = tam.search(limited ? scopes.subList(0, limit) : scopes, query.text());
        limited |= response.hits().values().stream().anyMatch(hits -> hits.size() > 10);
        var messages = new HashMap<Key, TamClient.Message>();
        response.hits().forEach((experiment, hits) -> hits.stream().limit(10).forEach(message ->
                messages.putIfAbsent(new Key(experiment, message.id()), message)));

        var ranked = new ArrayList<Ranked>();
        var ids = messages.keySet().stream().map(Key::messageId).distinct().toList();
        // One ACL join per batch, using the local receipt as the sole source of display text.
        for (int i = 0; i < ids.size(); i += 64) {
            var batch = ids.subList(i, Math.min(i + 64, ids.size()));
            for (var hit : mapper.visibleHits(actor, batch, query.checkCodes())) {
                var remote = messages.get(new Key(hit.experimentId(), hit.tamMessageId()));
                if (remote == null || hit.runId().equals(excludeRun) ||
                        (remote.runId() != null && !remote.runId().isBlank() && !remote.runId().equals(hit.runId()))) continue;
                var codes = query.checkCodes() ? confirmedCodes(hit) : Set.<String>of();
                query.rank(hit.summary(), codes).ifPresent(rank -> ranked.add(new Ranked(
                        new Match(Entry.of(hit.source(), hit.summary()), rank.reason()), rank.weight(), remote.score())));
            }
        }
        var sorted = ranked.stream().sorted(Comparator.comparingInt(Ranked::weight).reversed()
                .thenComparing(Comparator.comparingDouble(Ranked::score).reversed())
                .thenComparing(r -> r.match().entry().source().runId()))
                .limit(query.automatic() ? 3 : 10).map(Ranked::match).toList();
        return new Matches(sorted, limited || response.partial());
    }

    private Set<String> confirmedCodes(DiagnosisMapper.MemoryHit hit) {
        try {
            var snapshot = json.readTree(hit.resultJson());
            if (!hit.runId().equals(snapshot.path("runId").asText())
                    || hit.materialVersion() != snapshot.path("materialVersion").asInt()) return Set.of();
            var codes = new HashSet<String>();
            snapshot.path("findings").forEach(f -> codes.add(f.path("code").asText()));
            return codes;
        } catch (JsonProcessingException invalidSnapshot) {
            return Set.of();
        }
    }
}
