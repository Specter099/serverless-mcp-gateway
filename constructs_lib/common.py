"""Settings and cdk-nag suppressions shared by every Lambda in the pattern."""

from aws_cdk import aws_lambda as lambda_
from cdk_nag import NagSuppressions
from constructs import IConstruct

RUNTIME = lambda_.Runtime.PYTHON_3_14
ARCHITECTURE = lambda_.Architecture.ARM_64


def suppress_lambda_defaults(fn: lambda_.Function) -> None:
    """Document the expected findings on every Lambda and its execution role."""
    NagSuppressions.add_resource_suppressions(
        fn,
        [
            {
                "id": "AwsSolutions-L1",
                "reason": "cdk-nag treats the newest runtime constant in CDK as "
                "'latest', which can run ahead of what Lambda actually offers. "
                "RUNTIME is pinned to the newest runtime verified as deployable.",
            }
        ],
    )
    NagSuppressions.add_resource_suppressions(
        fn.role,
        [
            {
                "id": "AwsSolutions-IAM4",
                "reason": "AWSLambdaBasicExecutionRole only grants writes to this "
                "function's own log group.",
                "appliesTo": [
                    "Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
                ],
            },
            {
                "id": "AwsSolutions-IAM5",
                "reason": "X-Ray PutTraceSegments/PutTelemetryRecords do not "
                "support resource-level permissions.",
                "appliesTo": ["Resource::*"],
            },
        ],
        apply_to_children=True,
    )


def suppress_public_route(route: IConstruct, reason: str) -> None:
    NagSuppressions.add_resource_suppressions(
        route, [{"id": "AwsSolutions-APIG4", "reason": reason}]
    )
