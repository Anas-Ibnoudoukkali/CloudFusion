def inRun(Closure body) {
    dir("run-${env.BUILD_NUMBER}", body)
}

pipeline {
    agent { label "${params.EXECUTION_MODE == 'CLOUD' ? 'cloudfusion-cloud-deploy' : 'cloudfusion-local'}" }
    options {
        skipDefaultCheckout()
        disableConcurrentBuilds()
        timeout(time: 35, unit: 'MINUTES')
    }
    parameters {
        choice(name: 'EXECUTION_MODE', choices: ['LOCAL', 'CLOUD'], description: 'Local Kind validation or real cloud deployment')
        string(name: 'CLOUDFUSION_RUN_ID', defaultValue: '', description: 'Optional FastAPI pipeline run UUID for reconciliation')
        string(name: 'PUBLISH_BUILD_NUMBER', description: 'Build number of cloudfusion-build-publish with a published artifact')
    }
    stages {
        stage('Load trusted build artifact') {
            steps {
                script {
                    if (!(params.PUBLISH_BUILD_NUMBER ==~ /[1-9][0-9]{0,5}/)) {
                        error('PUBLISH_BUILD_NUMBER must be a positive numeric build number')
                    }
                    inRun {
                        deleteDir()
                        checkout scm
                        copyArtifacts(projectName: 'cloudfusion-build-publish',
                                      selector: specific(params.PUBLISH_BUILD_NUMBER),
                                      filter: 'artifacts/build-result.json', fingerprintArtifacts: true)
                    }
                }
            }
        }
        stage('Deploy application') {
            steps {
                script {
                    withCredentials([file(credentialsId: 'ghcr-pull-dockerconfig', variable: 'CF_PULL_CONFIG')]) {
                        inRun {
                            sh '''#!/bin/sh
set -eu
export PYTHONPATH="$PWD/backend"
exec /home/jenkins/agent/cloudfusion-venv/bin/python -B jenkins/scripts/deploy_application.py
'''
                        }
                    }
                }
            }
        }
    }
    post {
        always {
            script {
                inRun {
                    try {
                        archiveArtifacts artifacts: 'artifacts/deployment-result.json', allowEmptyArchive: true
                    } finally {
                        deleteDir()
                    }
                }
            }
        }
    }
}
