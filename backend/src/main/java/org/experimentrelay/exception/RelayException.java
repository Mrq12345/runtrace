package org.experimentrelay.exception;

import org.springframework.http.HttpStatus;

public final class RelayException extends RuntimeException {
    public final HttpStatus status;
    public final String code;
    public final String runId;

    public RelayException(HttpStatus status, String code, String message) {
        this(status, code, message, null);
    }

    public RelayException(HttpStatus status, String code, String message, String runId) {
        super(message);
        this.status = status;
        this.code = code;
        this.runId = runId;
    }

    public static RelayException conflict(String code, String message) {
        return new RelayException(HttpStatus.CONFLICT, code, message);
    }

    public static RelayException notFound(String code, String message) {
        return new RelayException(HttpStatus.NOT_FOUND, code, message);
    }

    public static RelayException badRequest(String code, String message) {
        return new RelayException(HttpStatus.BAD_REQUEST, code, message);
    }
}
