# Least-privilege policies, one per workload, per-resource ARNs only.

# Consumer Lambda: read the stream, write the measurements table
data "aws_iam_policy_document" "consumer" {
  statement {
    actions = [
      "kinesis:GetRecords",
      "kinesis:GetShardIterator",
      "kinesis:DescribeStream",
      "kinesis:ListShards",
    ]
    resources = [module.energy_stream.stream_arn]
  }

  statement {
    actions   = ["dynamodb:PutItem", "dynamodb:BatchWriteItem"]
    resources = [module.energy_measurements_table.table_arn]
  }
}

# API task role: tracking table (+ its index), publish events (endpoints and `events` pipeline tasks),
# invoke the Lambdas listed in var.invokable_lambda_names (one ARN each, nothing when the list is empty).
data "aws_iam_policy_document" "api_task" {
  statement {
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:Query",
      "dynamodb:BatchWriteItem",
    ]
    resources = [
      module.pipeline_runs_table.table_arn,
      "${module.pipeline_runs_table.table_arn}/index/*",
    ]
  }

  statement {
    actions   = ["kinesis:PutRecord", "kinesis:PutRecords", "kinesis:DescribeStream"]
    resources = [module.energy_stream.stream_arn]
  }

  dynamic "statement" {
    for_each = length(var.invokable_lambda_names) > 0 ? [1] : []
    content {
      actions = ["lambda:InvokeFunction"]
      resources = [
        for name in var.invokable_lambda_names :
        "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${name}"
      ]
    }
  }
}

data "aws_caller_identity" "current" {}
