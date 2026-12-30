# Vercel Deployment Guide

## Prerequisites
- Vercel account
- AWS credentials configured

## Environment Variables
Set these in Vercel dashboard:

```
AWS_ACCESS_KEY_ID=your_access_key_here
AWS_SECRET_ACCESS_KEY=your_secret_key_here
AWS_REGION=eu-central-1
USER_GOALS_TABLE_NAME=user-goals-table
USER_HABITS_TABLE_NAME=user-good-habits-table
USER_TABLE_NAME=user-table
USER_PAYMENTS_TABLE_NAME=user-payments-table
```

## Deployment Commands

### 1. Install Vercel CLI
```bash
npm i -g vercel
```

### 2. Login to Vercel
```bash
vercel login
```

### 3. Deploy
```bash
vercel
```

### 4. Production Deploy
```bash
vercel --prod
```

## API Endpoints
After deployment, your API will be available at:
- `https://your-project.vercel.app/health`
- `https://your-project.vercel.app/api/goals`
- `https://your-project.vercel.app/api/users`
- `https://your-project.vercel.app/api/habits`
- `https://your-project.vercel.app/api/payments`
- `https://your-project.vercel.app/trigger/payment/:userId`

