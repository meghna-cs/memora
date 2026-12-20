"""Immutable project credentials in AWS Secrets Manager."""

import re
from datetime import datetime
from secrets import compare_digest
from uuid import UUID

from pydantic import SecretStr

from .provider_secrets import SecretStoreError


NOT_FOUND = "ResourceNotFoundException"
RETRYABLE_CODES = {
    "InternalFailure", "InternalServiceError", "InternalServiceErrorException", "PriorRequestNotComplete",
    "RequestTimeout", "RequestTimeoutException", "ServiceUnavailable", "ServiceUnavailableException",
    "Throttling", "ThrottlingException", "TooManyRequestsException",
}
RETRYABLE_TRANSPORT = {
    "ConnectTimeoutError", "ConnectionClosedError", "EndpointConnectionError",
    "HTTPClientError", "ProxyConnectionError", "ReadTimeoutError", "ResponseParserError",
}
RECONCILE_CODES = {NOT_FOUND, "ResourceExistsException", "InvalidRequestException"}
KMS_ARN = re.compile(
    r"arn:(aws|aws-cn|aws-us-gov):kms:([a-z0-9-]+):([0-9]{12}):key/"
    r"(?:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|mrk-[0-9a-f]{32})"
)


class _AWSFailure(SecretStoreError):
    def __init__(self, code, *, retryable):
        super().__init__(retryable=retryable)
        self.code = code


def _new_client(region):
    import boto3
    from botocore.config import Config

    return boto3.client("secretsmanager", region_name=region, config=Config(
        connect_timeout=3, read_timeout=5, retries={"mode": "standard", "total_max_attempts": 2},
        ignore_configured_endpoint_urls=True,
    ))


class AWSProjectSecrets:
    def __init__(self, *, environment, region, prefix, kms_key_arn, client=None):
        kms = KMS_ARN.fullmatch(kms_key_arn)
        if (environment not in {"staging", "production"} or prefix != f"memora/{environment}/project-key"
                or not kms or not region or kms[2] != region):
            raise ValueError("Configure an environment-scoped AWS project prefix and a regional KMS key ARN.")
        self._prefix = prefix
        self._region = region
        self._kms_key = kms_key_arn
        self._arn_prefix = f"arn:{kms[1]}:secretsmanager:{region}:{kms[3]}:secret:"
        self._client = client

    def close(self):
        if self._client is not None:
            self._client.close()

    def _target(self, reference):
        root, _, version = reference.partition("/")
        try:
            if root != "project-key" or str(UUID(version)) != version:
                raise ValueError
        except ValueError:
            raise SecretStoreError() from None
        return f"{self._prefix}/{version}", version

    def _call(self, operation, **params):
        try:
            if self._client is None:
                self._client = _new_client(self._region)
            result = getattr(self._client, operation)(**params)
        except Exception as error:
            # Ignore SDK messages, request bodies, and response details. They can contain secrets.
            response = getattr(error, "response", {})
            details = response.get("Error", {}) if isinstance(response, dict) else {}
            code = details.get("Code") if isinstance(details, dict) else None
            code = code if isinstance(code, str) else None
            retryable = code in RETRYABLE_CODES or type(error).__name__ in RETRYABLE_TRANSPORT
            raise _AWSFailure(code if code in RECONCILE_CODES else None, retryable=retryable) from None
        if not isinstance(result, dict):
            raise SecretStoreError()
        return result

    def _identity(self, result, name):
        arn = result.get("ARN")
        if (result.get("Name") != name or not isinstance(arn, str)
                or not re.fullmatch(re.escape(f"{self._arn_prefix}{name}-") + r"[A-Za-z0-9]{6}", arn)):
            raise SecretStoreError()
        return arn

    def _describe(self, name, version):
        try:
            result = self._call("describe_secret", SecretId=name)
        except _AWSFailure as error:
            if error.code == NOT_FOUND:
                return None
            raise
        arn = self._identity(result, name)
        versions = result.get("VersionIdsToStages")
        deletion = result.get("DeletedDate")
        # Never adopt or schedule deletion of a name that holds a different credential version.
        if (result.get("KmsKeyId") != self._kms_key or not isinstance(versions, dict)
                or set(versions) != {version} or deletion is not None and not isinstance(deletion, datetime)):
            raise SecretStoreError()
        return arn, deletion

    def _read_version(self, name, arn, version):
        result = self._call("get_secret_value", SecretId=arn, VersionId=version)
        secret = result.get("SecretString")
        if (self._identity(result, name) != arn or result.get("VersionId") != version
                or not isinstance(secret, str) or not secret or "SecretBinary" in result):
            raise SecretStoreError()
        return SecretStr(secret)

    def check_new_reference(self, reference: str) -> None:
        """Check AWS connectivity and the reserved name before issuing a provider key."""
        name, version = self._target(reference)
        if self._describe(name, version) is not None:
            raise SecretStoreError()

    def put(self, reference: str, secret: SecretStr) -> None:
        name, version = self._target(reference)
        value = secret.get_secret_value()
        if not value:
            raise SecretStoreError()
        try:
            result = self._call("create_secret", Name=name, ClientRequestToken=version,
                                KmsKeyId=self._kms_key, SecretString=value)
        except _AWSFailure as error:
            if error.code != "ResourceExistsException" and not error.retryable:
                raise
            existing = self._describe(name, version)
            if existing is None:
                # The original write may still be taking effect. Never write another version.
                raise SecretStoreError(retryable=True) from None
            arn, deletion = existing
            if deletion is not None:
                raise SecretStoreError() from None
            saved = self._read_version(name, arn, version).get_secret_value()
            if not compare_digest(saved.encode("utf-8"), value.encode("utf-8")):
                raise SecretStoreError() from None
            return
        self._identity(result, name)
        if result.get("VersionId") != version:
            raise SecretStoreError()

    def get(self, reference: str) -> SecretStr | None:
        name, version = self._target(reference)
        existing = self._describe(name, version)
        if existing is None or existing[1] is not None:
            return None
        return self._read_version(name, existing[0], version)

    def delete(self, reference: str) -> None:
        # The worker calls this only after committing the provider revocation checkpoint.
        name, version = self._target(reference)
        existing = self._describe(name, version)
        if existing is None or existing[1] is not None:
            return
        arn = existing[0]
        try:
            result = self._call("delete_secret", SecretId=arn, RecoveryWindowInDays=7)
        except _AWSFailure as error:
            if error.code == NOT_FOUND:
                return
            if error.code != "InvalidRequestException" and not error.retryable:
                raise
            observed = self._describe(name, version)
            if observed is None or observed[0] == arn and observed[1] is not None:
                return
            raise
        if self._identity(result, name) != arn or not isinstance(result.get("DeletionDate"), datetime):
            raise SecretStoreError()
