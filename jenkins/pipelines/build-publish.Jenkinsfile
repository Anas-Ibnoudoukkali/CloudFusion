def inRun(Closure body) {
    dir("run-${env.BUILD_NUMBER}", body)
}

def applicationStep(String action) {
    // Action is a constant from this Jenkinsfile.
    sh """#!/bin/sh
set -eu
export PYTHONPATH="\$PWD/backend"
exec /home/jenkins/agent/cloudfusion-venv/bin/python -B jenkins/scripts/build_application.py ${action}
"""
}

pipeline {
    agent { label 'cloudfusion-local' }
    options {
        skipDefaultCheckout()
        disableConcurrentBuilds()
        timeout(time: 35, unit: 'MINUTES')
        copyArtifactPermission('cloudfusion-deploy')
    }
    parameters {
        choice(name: 'EXECUTION_MODE', choices: ['LOCAL', 'CLOUD'], description: 'Build and test amd64 for the selected deployment mode')
        string(name: 'CLOUDFUSION_RUN_ID', defaultValue: '', description: 'Optional FastAPI pipeline run UUID for reconciliation')
        string(name: 'APPLICATION_ID', description: 'CloudFusion application UUID')
        choice(name: 'OPERATION_KIND', choices: ['evaluation', 'deployment'], description: 'Type of CloudFusion operation')
        string(name: 'OPERATION_ID', description: 'Evaluation or deployment UUID')
        text(name: 'APPLICATION_CONFIG', description: 'JSON object matching the FastAPI ApplicationConfig contract')
        string(name: 'HEALTH_ATTEMPTS', defaultValue: '12', description: 'HTTP attempts (1–30)')
        string(name: 'HEALTH_DELAY_SECONDS', defaultValue: '2', description: 'Delay between HTTP attempts (1–10 seconds)')
        string(name: 'HEALTH_TIMEOUT_SECONDS', defaultValue: '3', description: 'Timeout per HTTP attempt (1–10 seconds)')
    }
    stages {
        stage('Validate configuration') {
            steps {
                script {
                    inRun {
                        deleteDir()
                        checkout scm
                        applicationStep('validate')
                    }
                }
            }
        }
        stage('Clone repository') {
            steps { script { inRun { applicationStep('clone') } } }
        }
        stage('Build image') {
            steps { script { inRun { applicationStep('build') } } }
        }
        stage('Test HTTP application') {
            steps { script { inRun { applicationStep('test') } } }
        }
        stage('Publish immutable image') {
            steps {
                script {
                    withCredentials([usernamePassword(credentialsId: 'ghcr-credentials',
                                                       usernameVariable: 'CF_GHCR_USER',
                                                       passwordVariable: 'CF_GHCR_TOKEN')]) {
                        inRun { applicationStep('publish') }
                    }
                }
            }
        }
    }
    post {
        success {
            script {
                inRun { archiveArtifacts artifacts: 'artifacts/build-result.json', fingerprint: true }
            }
        }
        cleanup {
            script {
                inRun {
                    try {
                        if (fileExists('work/build-state.json')) {
                            timeout(time: 2, unit: 'MINUTES') { applicationStep('cleanup') }
                        }
                    } finally {
                        deleteDir()
                    }
                }
            }
        }
    }
}
