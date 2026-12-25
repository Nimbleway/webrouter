# Read for each run and passed on through write-only arguments, so it is in no plan or state file.
ephemeral "aws_secretsmanager_secret_version" "database_password" {
  secret_id = var.database_password_secret_arn
}

resource "aws_db_subnet_group" "this" {
  name       = "webrouter-gateway"
  subnet_ids = var.private_subnet_ids
}

resource "aws_db_instance" "this" {
  identifier                = "webrouter-gateway"
  engine                    = "postgres"
  engine_version            = "17"
  instance_class            = "db.t4g.micro"
  allocated_storage         = 20
  storage_encrypted         = true
  db_name                   = "gateway"
  username                  = "gateway"
  password_wo               = ephemeral.aws_secretsmanager_secret_version.database_password.secret_string
  password_wo_version       = 1
  db_subnet_group_name      = aws_db_subnet_group.this.name
  vpc_security_group_ids    = [aws_security_group.gateway.id]
  backup_retention_period   = 7
  deletion_protection       = true
  final_snapshot_identifier = "webrouter-gateway-final"
}

resource "aws_secretsmanager_secret" "database_url" {
  name_prefix = "webrouter-gateway-database-url-"
}

resource "aws_secretsmanager_secret_version" "database_url" {
  secret_id = aws_secretsmanager_secret.database_url.id
  secret_string_wo = format("postgresql://gateway:%s@%s/gateway?sslmode=verify-full",
  ephemeral.aws_secretsmanager_secret_version.database_password.secret_string, aws_db_instance.this.endpoint)
  secret_string_wo_version = 1 # raise it when the password or the database's address changes
}
