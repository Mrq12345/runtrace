package org.experimentrelay.controller;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import java.security.Principal;
import java.util.UUID;
import org.experimentrelay.pojo.DiagnosisTypes.*;
import org.experimentrelay.service.DiagnosisService;
import org.experimentrelay.exception.RelayException;
import org.springframework.http.MediaType;
import org.springframework.http.ProblemDetail;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

@RestController
@RequestMapping("/api/experiments/{experimentId}/diagnoses")
class DiagnosisController {
    private final DiagnosisService diagnosis;

    DiagnosisController(DiagnosisService diagnosis) {
        this.diagnosis = diagnosis;
    }

    @PostMapping
    View start(Principal principal, @PathVariable UUID experimentId, @Valid @RequestBody Details request) {
        return diagnosis.start(actor(principal), experimentId.toString(), request);
    }

    @PostMapping(value = "/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    SseEmitter startStream(Principal principal, @PathVariable UUID experimentId, @Valid @RequestBody Details request) {
        return diagnosis.startStream(actor(principal), experimentId.toString(), request);
    }

    @GetMapping("/latest")
    View latest(Principal principal, @PathVariable UUID experimentId) {
        return diagnosis.latest(actor(principal), experimentId.toString());
    }

    @PostMapping("/{runId}/retry")
    View retry(Principal principal, @PathVariable UUID experimentId, @PathVariable UUID runId) {
        return diagnosis.retry(actor(principal), experimentId.toString(), runId.toString());
    }

    @GetMapping
    RunPage list(Principal principal, @PathVariable UUID experimentId,
                 @RequestParam(defaultValue = "0") @Min(0) int page,
                 @RequestParam(defaultValue = "10") @Min(1) @Max(50) int size) {
        return diagnosis.list(actor(principal), experimentId.toString(), page, size);
    }

    @GetMapping("/{runId}")
    View get(Principal principal, @PathVariable UUID experimentId, @PathVariable UUID runId) {
        return diagnosis.get(actor(principal), experimentId.toString(), runId.toString());
    }

    @PostMapping("/{runId}/resume")
    View resume(Principal principal, @PathVariable UUID experimentId, @PathVariable UUID runId,
                @Valid @RequestBody Resume request) {
        return diagnosis.resume(actor(principal), experimentId.toString(), runId.toString(), request);
    }

    @PostMapping("/{runId}/confirm")
    View confirm(Principal principal, @PathVariable UUID experimentId, @PathVariable UUID runId,
                 @Valid @RequestBody Confirm request) {
        return diagnosis.confirm(actor(principal), experimentId.toString(), runId.toString(), request);
    }

    @GetMapping("/{runId}/runtime")
    java.util.Map<?, ?> runtime(Principal principal, @PathVariable UUID experimentId, @PathVariable UUID runId) {
        return diagnosis.runtime(actor(principal),experimentId.toString(),runId.toString(),false);
    }

    @GetMapping("/{runId}/feedback")
    org.springframework.http.ResponseEntity<Feedback> feedback(
            Principal principal, @PathVariable UUID experimentId, @PathVariable UUID runId) {
        return org.springframework.http.ResponseEntity.of(diagnosis.feedback(
                actor(principal), experimentId.toString(), runId.toString()));
    }

    @PutMapping("/{runId}/feedback")
    Feedback feedback(Principal principal, @PathVariable UUID experimentId, @PathVariable UUID runId,
                      @Valid @RequestBody Feedback feedback) {
        return diagnosis.saveFeedback(actor(principal), experimentId.toString(), runId.toString(), feedback);
    }

    @PostMapping("/{runId}/terminate")
    java.util.Map<?, ?> terminate(Principal principal, @PathVariable UUID experimentId, @PathVariable UUID runId) {
        return diagnosis.runtime(actor(principal),experimentId.toString(),runId.toString(),true);
    }

    @GetMapping(value="/{runId}/report", produces="text/markdown;charset=UTF-8")
    String report(Principal principal, @PathVariable UUID experimentId, @PathVariable UUID runId) {
        View view=diagnosis.get(actor(principal),experimentId.toString(),runId.toString());
        try {
            String payload=new com.fasterxml.jackson.databind.ObjectMapper().findAndRegisterModules()
                    .writerWithDefaultPrettyPrinter().writeValueAsString(view);
            String fence="~~~";
            while (payload.contains(fence)) fence+="~";
            return "# 实验排查交接报告\n\n运行："+runId+"\n\n材料版本："+view.result().materialVersion()
                    +"\n\n人工确认："+(view.confirmedAt()!=null ? "已确认" : "待审核")
                    +"\n\n包含现象、建议、待补信息、来源与执行追踪。建议仍需人工核查。\n\n"+fence+"json\n"+payload+"\n"+fence+"\n";
        } catch (com.fasterxml.jackson.core.JsonProcessingException error) {
            throw new IllegalStateException("Cannot export diagnosis",error);
        }
    }

    private String actor(Principal principal) {
        return principal == null ? "local" : principal.getName();
    }

    @ExceptionHandler(RelayException.class)
    ProblemDetail relayError(RelayException error) {
        ProblemDetail response = ProblemDetail.forStatusAndDetail(error.status, error.getMessage());
        response.setProperty("code", error.code);
        if (error.runId != null) response.setProperty("runId", error.runId);
        return response;
    }
}
