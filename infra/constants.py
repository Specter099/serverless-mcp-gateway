"""Values shared across stacks. Change the runtime here and only here."""

from aws_cdk import aws_lambda as lambda_

RUNTIME = lambda_.Runtime.PYTHON_3_13
ARCHITECTURE = lambda_.Architecture.ARM_64
APP_PORT = 8080
HEALTH_PATH = "/healthz"
INVOKE_SCOPE = "invoke"
