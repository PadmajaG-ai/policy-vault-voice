# Deploys Policy Vault Voice to Cloud Run. Run from this folder in PowerShell:  .\deploy.ps1
# If Windows blocks scripts, run once:  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
$PROJECT = "policy-vault-510216"
$REGION  = "asia-south1"          # where the web server runs
$SERVICE = "policy-vault-voice"
$SA_NAME = "pv-voice"
$SA      = "$SA_NAME@$PROJECT.iam.gserviceaccount.com"
# Signs sign-in tokens; a new one each deploy simply signs everyone out.
$SECRET  = -join ((48..57) + (97..102) | Get-Random -Count 16 | ForEach-Object { [char]$_ }) + (Get-Random)

gcloud config set project $PROJECT
Write-Host "1/4 Enabling services (safe to re-run)..."
gcloud services enable run.googleapis.com aiplatform.googleapis.com firestore.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com

Write-Host "2/4 Firestore database (an 'already exists' error here is fine)..."
gcloud firestore databases create --location=$REGION 2>$null

Write-Host "3/4 Service account with only the two permissions it needs..."
gcloud iam service-accounts create $SA_NAME --display-name "Policy Vault Voice" 2>$null
gcloud projects add-iam-policy-binding $PROJECT --member "serviceAccount:$SA" --role roles/aiplatform.user --condition=None --quiet | Out-Null
gcloud projects add-iam-policy-binding $PROJECT --member "serviceAccount:$SA" --role roles/datastore.user --condition=None --quiet | Out-Null

Write-Host "4/4 Building and deploying (takes 3-5 minutes)..."
gcloud run deploy $SERVICE --source . --region $REGION --service-account $SA --allow-unauthenticated `
  --timeout 3600 --max-instances 2 --concurrency 20 --session-affinity `
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=$PROJECT,GOOGLE_CLOUD_LOCATION=us-central1,LIVE_MODEL=gemini-3.8-live,STORE=firestore,EHS=local,MAX_SESSION_SECONDS=600,SESSION_SECRET=$SECRET"

Write-Host "Done. Open the URL above. Officer screen: <URL>/officer"
