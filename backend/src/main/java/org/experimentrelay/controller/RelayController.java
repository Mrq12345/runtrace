package org.experimentrelay.controller;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import java.io.IOException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.Principal;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.experimentrelay.client.TamClient;
import org.experimentrelay.service.impl.TeamMemoryService;
import org.experimentrelay.service.MarkdownExport;
import org.experimentrelay.service.RelayService;
import org.experimentrelay.exception.RelayException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.CacheControl;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ProblemDetail;
import org.springframework.http.ResponseEntity;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MaxUploadSizeExceededException;
import org.springframework.web.multipart.MultipartFile;

import static org.experimentrelay.pojo.RelayTypes.*;

@RestController
@RequestMapping("/api")
class RelayController {
    private final RelayService relay;
    private final boolean groupMode;
    private final TeamMemoryService memory;
    private final TamClient tam;

    RelayController(RelayService relay, @Value("${relay.group-mode}") boolean groupMode,
                   TeamMemoryService memory, TamClient tam) {
        this.relay = relay;
        this.groupMode = groupMode;
        this.memory = memory;
        this.tam = tam;
    }

    @GetMapping("/health")
    Map<String, String> health() {
        return Map.of("status", "up");
    }

    @GetMapping("/session")
    ResponseEntity<Map<String, Object>> session(Principal principal, CsrfToken csrf) {
        boolean signedIn = !groupMode || principal != null;
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(Map.of(
                "groupMode", groupMode, "signedIn", signedIn, "username", signedIn ? actor(principal) : "",
                "csrfHeader", csrf.getHeaderName(), "csrfToken", csrf.getToken(), "teamMemoryEnabled", tam.enabled()));
    }

    record PublishMemory(@NotBlank @Size(max = 800) String summary) {}

    @GetMapping("/experiments/{experimentId}/diagnoses/{runId}/team-memory")
    ResponseEntity<TeamMemoryService.Entry> publishedMemory(Principal principal,
            @PathVariable UUID experimentId, @PathVariable UUID runId) {
        var entry = memory.published(actor(principal), experimentId.toString(), runId.toString());
        return entry.isPresent() ? ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(entry.get())
                : ResponseEntity.noContent().cacheControl(CacheControl.noStore()).build();
    }

    @PutMapping("/experiments/{experimentId}/diagnoses/{runId}/team-memory")
    TeamMemoryService.Entry publishMemory(Principal principal, @PathVariable UUID experimentId, @PathVariable UUID runId,
                                         @Valid @RequestBody PublishMemory request) {
        return memory.publish(actor(principal), experimentId.toString(), runId.toString(), request.summary());
    }

    @GetMapping("/team-memory")
    ResponseEntity<List<TeamMemoryService.Entry>> searchMemory(Principal principal,
            @RequestParam @NotBlank @Size(max = 240) String q) {
        var result = memory.search(actor(principal), q);
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .header("X-Search-Partial", Boolean.toString(result.partial())).body(result.entries());
    }

    @GetMapping("/experiments/{experimentId}/diagnoses/{runId}/related-memories")
    ResponseEntity<TeamMemoryService.Related> related(Principal principal,
            @PathVariable UUID experimentId, @PathVariable UUID runId,
            @RequestParam(defaultValue = "") @Size(max = 240) String context) {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .body(memory.related(actor(principal), experimentId.toString(), runId.toString(), context));
    }

    @PostMapping("/experiments")
    ResponseEntity<Experiment> create(Principal principal, @Valid @RequestBody Materials materials) {
        Experiment experiment = relay.create(actor(principal), materials);
        return ResponseEntity.created(URI.create("/api/experiments/" + experiment.id())).body(experiment);
    }

    @GetMapping("/experiments")
    ExperimentPage list(Principal principal, @RequestParam(defaultValue = "0") @Min(0) int page,
                        @RequestParam(defaultValue = "20") @Min(1) @Max(100) int size) {
        return relay.list(actor(principal), page, size);
    }

    @GetMapping("/experiments/{id}")
    Experiment experiment(Principal principal, @PathVariable String id) {
        return relay.experiment(actor(principal), id);
    }

    @PutMapping("/experiments/{id}/materials")
    Experiment update(Principal principal, @PathVariable String id, @Valid @RequestBody MaterialUpdate update) {
        return relay.update(actor(principal), id, update);
    }

    @GetMapping("/experiments/{id}/handover")
    Handover handover(Principal principal, @PathVariable String id) {
        return relay.handover(actor(principal), id);
    }

    @PostMapping("/experiments/{id}/handover/generate")
    Handover generate(Principal principal, @PathVariable String id) {
        return relay.generate(actor(principal), id);
    }

    @PostMapping("/experiments/{id}/handover/confirm")
    Handover confirm(Principal principal, @PathVariable String id, @Valid @RequestBody Confirmation request) {
        return relay.confirm(actor(principal), id, request);
    }

    @PostMapping("/experiments/{id}/handover/reopen")
    Experiment reopen(Principal principal, @PathVariable String id, @Valid @RequestBody Confirmation request) {
        return relay.reopen(actor(principal), id, request);
    }

    @GetMapping("/experiments/{id}/handover/history")
    List<HistoryEntry> history(Principal principal, @PathVariable String id) {
        return relay.history(actor(principal), id);
    }

    @GetMapping("/experiments/{id}/handover/history/{version}")
    Snapshot snapshot(Principal principal, @PathVariable String id, @PathVariable int version) {
        return relay.snapshot(actor(principal), id, version);
    }

    @GetMapping("/experiments/{id}/handover/history/{version}/markdown")
    ResponseEntity<byte[]> markdown(Principal principal, @PathVariable String id, @PathVariable int version) {
        var snapshot = relay.snapshot(actor(principal), id, version);
        return download("handover-" + snapshot.handover().experimentId() + "-v" + version + ".md",
                MarkdownExport.render(snapshot), new MediaType("text", "markdown", StandardCharsets.UTF_8));
    }

    @GetMapping("/experiments/{id}/shares")
    List<String> shares(Principal principal, @PathVariable String id) {
        return relay.shares(actor(principal), id);
    }

    @PostMapping("/experiments/{id}/shares")
    List<String> share(Principal principal, @PathVariable String id, @Valid @RequestBody ShareRequest request) {
        return relay.share(actor(principal), id, request.username());
    }

    @DeleteMapping("/experiments/{id}/shares/{username}")
    List<String> unshare(Principal principal, @PathVariable String id, @PathVariable String username) {
        return relay.unshare(actor(principal), id, username);
    }

    @GetMapping("/experiments/{id}/attachments")
    List<Attachment> attachments(Principal principal, @PathVariable String id) {
        return relay.attachments(actor(principal), id);
    }

    @PostMapping(path = "/experiments/{id}/attachments", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    Experiment upload(Principal principal, @PathVariable String id, @RequestParam @Min(1) int expectedMaterialVersion,
                      @RequestParam AttachmentKind kind, @RequestParam MultipartFile file) throws IOException {
        return relay.upload(actor(principal), id, expectedMaterialVersion, kind, file.getOriginalFilename(), file.getBytes());
    }

    @GetMapping("/experiments/{id}/attachments/{attachmentId}")
    ResponseEntity<byte[]> attachment(Principal principal, @PathVariable String id, @PathVariable String attachmentId) {
        var content = relay.attachment(actor(principal), id, attachmentId);
        return download(content.attachment().fileName(), content.text(), new MediaType("text", "plain", StandardCharsets.UTF_8));
    }

    private ResponseEntity<byte[]> download(String name, String text, MediaType type) {
        return ResponseEntity.ok().contentType(type).cacheControl(CacheControl.noStore())
                .header(HttpHeaders.CONTENT_DISPOSITION, ContentDisposition.attachment()
                        .filename(name, StandardCharsets.UTF_8).build().toString())
                .body(text.getBytes(StandardCharsets.UTF_8));
    }

    private String actor(Principal principal) {
        return principal == null ? "local" : principal.getName();
    }

    @ExceptionHandler(RelayException.class)
    ProblemDetail handleRelayError(RelayException error) {
        ProblemDetail detail = ProblemDetail.forStatusAndDetail(error.status, error.getMessage());
        detail.setProperty("code", error.code);
        return detail;
    }

    @ExceptionHandler(MethodArgumentNotValidException.class)
    ProblemDetail handleValidation(MethodArgumentNotValidException error) {
        ProblemDetail detail = ProblemDetail.forStatusAndDetail(HttpStatus.BAD_REQUEST, "请检查请求中的必填字段和长度。");
        detail.setProperty("code", "validation_failed");
        detail.setProperty("fields", error.getFieldErrors().stream().map(field -> field.getField()).distinct().toList());
        return detail;
    }

    @ExceptionHandler(MaxUploadSizeExceededException.class)
    ProblemDetail handleUploadLimit(MaxUploadSizeExceededException error) {
        ProblemDetail detail = ProblemDetail.forStatusAndDetail(HttpStatus.PAYLOAD_TOO_LARGE, "附件请求超过 64 KB 限制。");
        detail.setProperty("code", "upload_too_large");
        return detail;
    }
}
