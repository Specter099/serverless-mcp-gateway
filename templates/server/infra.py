"""Optional infrastructure hook for the __NAME__ server. Delete if unused.

``configure`` runs after the server's Lambda function is created, inside the
gateway stack. Use it for IAM grants and extra resources this server needs.
"""

from aws_cdk import Stack
from aws_cdk import aws_lambda as lambda_


def configure(function: lambda_.Function, stack: Stack) -> None:
    # Example: grant read access to a bucket that already exists.
    # bucket = s3.Bucket.from_bucket_name(stack, "Data", "data-<account-id>-<region>-an")
    # bucket.grant_read(function)
    pass
