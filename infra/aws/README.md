# Deploying the RBI RAG app on AWS

Two ways, both with **Qdrant Cloud** as the vector store (you already use it) and nothing deployed until
you run the commands yourself. Every command here runs in **your** AWS account and can cost money: read
the cost section first, and use the teardown section when you are done.

| | E. One EC2 instance + docker compose (recommended to start) | F. ECS Fargate + ECR + Secrets Manager (Terraform) |
|---|---|---|
| What runs | app, Postgres, Redis, Caddy (HTTPS), optional Prometheus + Grafana, all on one VM | one Fargate task (app + Redis sidecar) behind a load balancer; state on EFS; optional RDS |
| Effort | about 30 minutes, no Terraform | about 45 minutes, Terraform + AWS CLI |
| Rough monthly cost (estimate, see below) | about USD 20-40 | about USD 60-95 |
| Good for | demo, portfolio, interviews | showing a managed, "production-shaped" setup |

Region below is `ap-south-1` (Mumbai). Change it everywhere if you use another one.

---

## Before you start (both paths)

1. **AWS account and CLI.** Install the AWS CLI v2 and run `aws configure` (or `aws configure sso`)
   with a user that can create EC2 / ECS resources. Check with `aws sts get-caller-identity`.
2. **Billing alarm.** In the console: Billing → Budgets → Create budget → "Monthly cost budget", e.g.
   USD 30, with an email alert. Do this first.
3. **Qdrant Cloud.** Your cluster URL and API key (cloud.qdrant.io → Clusters → your cluster → API keys).
   Pick a cluster region close to `ap-south-1` if you can.
4. **Groq key** (console.groq.com/keys) and, optionally, a Gemini key for the backup model.
5. **A JWT secret:** `python -c "import secrets; print(secrets.token_urlsafe(48))"`.

Keep the keys out of git: they go in `.env` on the server (path E) or in Secrets Manager (path F).

---

## E. One EC2 instance with docker compose

Files: `infra/aws/ec2/compose.ec2.yml`, `infra/aws/ec2/Caddyfile`, `infra/aws/ec2/user-data.sh`.

**E1. Security group.** EC2 → Security Groups → Create:
- inbound SSH (22) from **My IP** only,
- inbound HTTP (80) and HTTPS (443) from My IP for a private demo, or 0.0.0.0/0 if it must be public,
- nothing else (Postgres, Redis, Prometheus and Grafana are never exposed).

**E2. Launch the instance.** EC2 → Launch instance:
- AMI: **Amazon Linux 2023** (x86_64), type **t3.medium** (4 GB RAM; t3.small with 2 GB works but the
  first build and ingest are slow), 30 GB gp3 disk,
- your key pair, the security group from E1,
- Advanced details → User data: paste `infra/aws/ec2/user-data.sh` (installs Docker, compose, swap).

Or with the CLI (replace the IDs):
```bash
aws ec2 run-instances --region ap-south-1 --image-id resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 \
  --instance-type t3.medium --key-name YOUR_KEY --security-group-ids sg-XXXX \
  --block-device-mappings 'DeviceName=/dev/xvda,Ebs={VolumeSize=30,VolumeType=gp3}' \
  --user-data file://infra/aws/ec2/user-data.sh --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=rbi-rag}]'
```
Optional: allocate an **Elastic IP** and associate it, so the address survives a stop/start.

**E3. Copy the app.** From your machine (PowerShell or Git Bash), with the dataset inside the app folder:
```bash
scp -i YOUR_KEY.pem -r rag-app ec2-user@<PUBLIC_IP>:~/rbi-rag
# or: ssh in and `git clone` your repository into ~/rbi-rag
```
Leave out `data/` and your local `.env` (you write a new `.env` on the server in E4).

**E4. Write `.env` on the server.** `ssh -i YOUR_KEY.pem ec2-user@<PUBLIC_IP>`, then:
```bash
cd ~/rbi-rag && cp .env.example .env && nano .env
```
Set at least:
```
JWT_SECRET=<the long random value>
GROQ_API_KEY=<your key>
QDRANT_URL=https://<your-cluster>.cloud.qdrant.io:6333
QDRANT_API_KEY=<your key>
POSTGRES_PASSWORD=<a long random value>
RAG_APP_DB_PASSWORD=<another long random value>
GRAFANA_ADMIN_PASSWORD=<another one, if you use the monitoring profile>
SITE_ADDRESS=:80                     # or rag.yourdomain.com for HTTPS (E7)
```
The dataset is expected inside the app folder (`~/rbi-rag/synthetic-rbi`); if it is elsewhere, add
`EC2_DATASET_DIR=/home/ec2-user/synthetic-rbi` (an absolute path).
Remove or comment the Windows paths (`DOCS_DIR=...`) if you copied your own `.env`: the compose file
sets the container paths itself, so they are ignored anyway.

**E5. Start it.**
```bash
cd ~/rbi-rag && chmod 600 .env
alias dc='docker compose --env-file .env -f infra/aws/ec2/compose.ec2.yml'   # used in every step below
set -a; . ./.env; set +a          # so $POSTGRES_PASSWORD and $RAG_APP_DB_PASSWORD are set in this shell
dc up -d --build                  # first build: about 5-10 minutes
dc run --rm app setup-db --admin-url "postgresql://postgres:${POSTGRES_PASSWORD}@postgres:5432/postgres" \
  --app-password "$RAG_APP_DB_PASSWORD"
dc run --rm app ingest            # embeds into Qdrant Cloud, once
dc restart app
```
If your Qdrant Cloud collection already holds the index from your Windows runs with the same embedder,
ingest only re-reads the files and skips unchanged ones.

**E6. Check it.** Open `http://<PUBLIC_IP>/`, log in as `trnge1000` (password `Demo@2026` unless you
changed `DEMO_PASSWORD`), ask a question. `dc ps` should show the app as `healthy`.
Logs: `dc logs -f app`.

**E7. HTTPS (recommended).** Point a DNS A record (e.g. `rag.yourdomain.com`) at the Elastic IP, set
`SITE_ADDRESS=rag.yourdomain.com` in `.env`, open 80 and 443, then `dc up -d caddy`. Caddy gets and renews a Let's Encrypt
certificate by itself.

**E8. Monitoring (optional).**
`dc --profile monitoring up -d`, then from your machine
`ssh -i YOUR_KEY.pem -L 3000:localhost:3000 -L 9090:localhost:9090 ec2-user@<PUBLIC_IP>` and open
http://localhost:3000 (Grafana) and http://localhost:9090 (Prometheus). They listen on the instance's
localhost only.

**E9. Updating.** Copy or `git pull` the new code, then `dc up -d --build app`. To use the image CI
pushed to GHCR instead of building on the instance: `APP_IMAGE=ghcr.io/<you>/<repo>:latest` in `.env`,
then `dc pull app && dc up -d app` (a private GHCR package needs `docker login ghcr.io` first).

**Backups.** Postgres here only holds the synthetic seed data (re-creatable with `setup-db`); the app's
own state (audit log, traces, cost ledger) is in the `app_data` volume. For anything you want to keep,
take an EBS snapshot (EC2 → Volumes → Create snapshot) or use AWS Backup.

---

## F. ECS Fargate with Terraform (optional)

Files: `infra/aws/terraform/*.tf`, `infra/aws/Dockerfile.dataset`. It creates: an ECR repository, one
Fargate service (1 vCPU, 2 GB) with a Redis sidecar, an Application Load Balancer (HTTP, or HTTPS with an
ACM certificate), EFS for `/app/data`, Secrets Manager secrets, a CloudWatch log group, IAM roles and
security groups, and optionally a small RDS Postgres. It uses your account's default VPC and public
subnets, so there is no NAT gateway to pay for. `terraform validate` passes with the AWS provider 5.80;
it has not been applied to a real account.

**F1. Create the infrastructure.** Install Terraform 1.6+, then:
```bash
cd infra/aws/terraform
cp terraform.tfvars.example terraform.tfvars    # set qdrant_url, allowed_cidrs (your IP), optionally certificate_arn
terraform init
terraform plan        # read what it will create
terraform apply
```
The service starts with no image yet and keeps retrying until F3; that is expected.

**F2. Put the secret values in.** Terraform creates the secrets with the placeholder `REPLACE_ME` and never
sees the real values:
```bash
aws secretsmanager put-secret-value --region ap-south-1 --secret-id rbi-rag/JWT_SECRET     --secret-string '<long random value>'
aws secretsmanager put-secret-value --region ap-south-1 --secret-id rbi-rag/GROQ_API_KEY   --secret-string '<groq key>'
aws secretsmanager put-secret-value --region ap-south-1 --secret-id rbi-rag/QDRANT_API_KEY --secret-string '<qdrant key>'
```
(On Windows PowerShell use double quotes.) The app refuses to start while JWT_SECRET is still the placeholder.

**F3. Build and push the image** (with the dataset baked in, because a Fargate task has no host folder):
```bash
REPO=$(terraform output -raw ecr_repository_url)
aws ecr get-login-password --region ap-south-1 | docker login --username AWS --password-stdin "${REPO%%/*}"
cd ../../..                                          # the app folder
docker build -t rbi-rag:local .
docker build -f infra/aws/Dockerfile.dataset --build-arg BASE_IMAGE=rbi-rag:local -t "$REPO:latest" ./synthetic-rbi
docker push "$REPO:latest"
aws ecs update-service --region ap-south-1 --cluster rbi-rag --service rbi-rag --force-new-deployment
```
(Dataset next to the app folder: use `../synthetic-rbi` as the last argument of the second build.)

**F4. Build the index once** (a one-off task with the same settings, running `ingest`):
```bash
cd infra/aws/terraform
aws ecs run-task --region ap-south-1 --cluster rbi-rag --launch-type FARGATE --task-definition rbi-rag \
  --network-configuration "awsvpcConfiguration={subnets=[$(terraform output -raw subnets)],securityGroups=[$(terraform output -raw task_security_group)],assignPublicIp=ENABLED}" \
  --overrides '{"containerOverrides":[{"name":"app","command":["ingest","--quiet"]}]}'
```
Watch it in CloudWatch Logs (`/ecs/rbi-rag`, stream prefix `app`). Then open `terraform output -raw url`.

**F5. Postgres (optional).** Without it the SQL tool uses the app's read-only SQLite copy of the seed
data, with the same tenant rewrite (no row-level security). With `create_rds = true` and
`optional_secrets = ["DATABASE_URL", "ADMIN_DATABASE_URL"]`: `terraform apply`, read the master password
from the secret in `terraform output rds_master_secret_arn`, put
`postgresql://postgres:<password>@<rds_endpoint>:5432/postgres` into `rbi-rag/ADMIN_DATABASE_URL` and
`postgresql://rag_app:<app password>@<rds_endpoint>:5432/ragbank` into `rbi-rag/DATABASE_URL`, run a
one-off task like F4 with `"command":["setup-db","--app-password","<app password>"]`, then
force a new deployment. Afterwards, set `rbi-rag/ADMIN_DATABASE_URL` back to `REPLACE_ME` so the
running app does not hold the admin login.

**F6. CI deploys (optional).** In GitHub: create an IAM role that GitHub's OIDC provider may assume, with
ECR push rights on this repository; add the secret `AWS_ROLE_ARN`, the variables `AWS_REGION` and
`ECR_REPOSITORY` (`rbi-rag`) and `ENABLE_IMAGE_PUSH=true`. The `push` job in `.github/workflows/ci.yml`
then pushes the plain app image after the tests and the eval gate pass. For Fargate you need the
dataset image (F3), so keep F3 as the deploy step, or add the dataset build to the job.

Monitoring on Fargate: the load balancer blocks `/metrics` from outside. Use path E's Prometheus and
Grafana, or Amazon Managed Prometheus / Grafana (extra cost), if you need dashboards there.

---

## Estimated monthly cost

**These are estimates, not quotes.** They are rough on-demand prices for `ap-south-1` as best known
when this was written (December 2026), not checked against AWS today. Prices change and differ by
region; check every line in the AWS Pricing Calculator (calculator.aws) before you launch. Free tier,
credits and taxes (GST) are not included. Qdrant Cloud's free 1 GB cluster and Groq's free tier are
assumed.

Path E (one instance, running all month):

| Item | Estimate (USD/month) |
|---|---|
| EC2 t3.medium on-demand (t3.small: about half) | 30 - 35 (t3.small 15 - 18) |
| EBS gp3 30 GB | 2.5 - 3.5 |
| Public IPv4 address (charged per hour, also for an Elastic IP) | about 3.6 |
| Data transfer out (a demo's traffic) | 0 - 2 |
| Snapshots (optional) | 0 - 2 |
| **Total** | **about 20 - 45** |

Stopping the instance when you are not demoing stops the EC2 charge (the disk and IP still cost a little).

Path F (Fargate, one task all month):

| Item | Estimate (USD/month) |
|---|---|
| Fargate 1 vCPU + 2 GB, 24x7 | 35 - 45 |
| Application Load Balancer (hourly + light use) | 18 - 25 |
| Public IPv4 (task + load balancer nodes) | 7 - 12 |
| Secrets Manager (3-6 secrets at about 0.40 each) | 1.2 - 2.5 |
| EFS (a few hundred MB) and CloudWatch Logs (14 days) | 1 - 5 |
| ECR storage (about 1-2 GB of images) | 0.1 - 0.3 |
| RDS db.t4g.micro + 20 GB gp3 (only with create_rds) | 15 - 20 |
| **Total** | **about 60 - 95** (40 - 75 without RDS) |

---

## Teardown

**Path E**
```bash
cd ~/rbi-rag && docker compose --env-file .env -f infra/aws/ec2/compose.ec2.yml down -v   # -v also removes the volumes
```
Then in the console (or CLI): terminate the instance; delete its EBS volume if "delete on termination"
was off; **release the Elastic IP** (an unattached one is still charged); delete snapshots and the
security group. Your Qdrant Cloud collection stays: delete it in the Qdrant console if you want.

**Path F**
```bash
cd infra/aws/terraform
terraform destroy      # ECR images, secrets (recovery window 0), EFS, logs, load balancer, RDS (no final snapshot)
```
Then check in the console that nothing is left: ECS, Load Balancers, EFS, RDS, Secrets Manager,
CloudWatch log groups, ECR. Remove the GitHub OIDC role if you made one.

Last, look at Billing → Bills a day later to confirm the charges stopped.

---

## Security checklist

- Keys only in `.env` on the server (mode 600: `chmod 600 .env`) or in Secrets Manager; never in git or the image.
- Restrict SSH to your IP; restrict 80/443 too while it is a private demo.
- Change the demo password (`DEMO_PASSWORD`, then `python scripts/seed_users.py`) before sharing the URL.
- Set `METRICS_TOKEN` if `/metrics` could ever be reachable from outside (both paths block it at the proxy).
- The data is synthetic. Real bank documents need a proper review first (data residency, RBI outsourcing
  and IT rules, encryption keys, access logging), which this setup does not cover.
