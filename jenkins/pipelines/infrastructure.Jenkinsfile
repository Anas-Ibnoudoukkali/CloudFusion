def inRun(Closure body) {
    dir("run-${env.BUILD_NUMBER}", body)
}

def infraStep(String phase, boolean capture = false) {
    sh(returnStdout: capture, script: """#!/bin/sh
set -eu
exec python3 -B jenkins/scripts/infrastructure.py ${phase}
""")
}

def withInfraCredentials(Closure body) {
    if (params.TARGET_PROVIDER == 'AWS') {
        withCredentials([file(credentialsId: 'cloudfusion-aws-credentials', variable: 'CF_AWS_CREDENTIALS')], body)
    } else if (params.TARGET_PROVIDER == 'OCI') {
        withCredentials([
            string(credentialsId: 'cloudfusion-oci-tenancy-ocid', variable: 'CF_OCI_TENANCY_OCID'),
            string(credentialsId: 'cloudfusion-oci-user-ocid', variable: 'CF_OCI_USER_OCID'),
            string(credentialsId: 'cloudfusion-oci-fingerprint', variable: 'CF_OCI_FINGERPRINT'),
            file(credentialsId: 'cloudfusion-oci-api-key', variable: 'CF_OCI_PRIVATE_KEY')
        ], body)
    } else {
        error('Unsupported infrastructure provider')
    }
}

pipeline {
    agent { label 'cloudfusion-infra' }
    options {
        skipDefaultCheckout()
        disableConcurrentBuilds()
        timeout(time: 100, unit: 'MINUTES')
    }
    parameters {
        choice(name: 'TARGET_PROVIDER', choices: ['AWS', 'OCI'], description: 'Operator-mapped Terraform root')
        choice(name: 'INFRA_ACTION', choices: ['plan', 'apply', 'destroy'], description: 'Review only, approved apply, or separately approved destroy')
    }
    stages {
        stage('Preflight') {
            steps {
                script {
                    inRun {
                        deleteDir()
                        def revision = checkout(scm).GIT_COMMIT
                        def inputId = [AWS: 'cloudfusion-aws-inputs', OCI: 'cloudfusion-oci-inputs'][params.TARGET_PROVIDER]
                        if (!inputId) { error('Unsupported infrastructure provider') }
                        withCredentials([file(credentialsId: inputId, variable: 'CF_INFRA_INPUTS')]) {
                            withEnv(["CF_INFRA_REVISION=${revision}"]) {
                                env.CF_INFRA_DIR = infraStep('prepare', true).trim()
                            }
                        }
                    }
                }
            }
        }
        stage('Initialize remote state') {
            steps { script { withInfraCredentials { inRun { infraStep('init') } } } }
        }
        stage('Validate Terraform') {
            steps { script { withInfraCredentials { inRun { infraStep('validate') } } } }
        }
        stage('Save plan') {
            steps { script { withInfraCredentials { inRun { infraStep('plan') } } } }
        }
        stage('Approve apply') {
            when { expression { params.INFRA_ACTION == 'apply' } }
            steps {
                script {
                    inRun {
                        def review = readFile('artifacts/infrastructure-review.json')
                        def digest = review.readLines().find { it.contains('"plan_sha256"') }?.find(/[a-f0-9]{64}/)
                        if (!digest) { error('The saved plan digest is missing') }
                        def approver = timeout(time: 15, unit: 'MINUTES') {
                            input(id: 'approve-infra-apply', message: "Approve this exact Terraform apply plan?\n${review}",
                                  ok: 'Approve apply', submitter: 'cloudfusion-infra-apply', submitterParameter: 'APPROVED_BY')
                        }
                        env.CF_APPROVAL_ACTOR = approver.toString()
                        env.CF_APPROVAL_SHA256 = digest
                    }
                }
            }
        }
        stage('Confirm destroy') {
            when { expression { params.INFRA_ACTION == 'destroy' } }
            steps {
                script {
                    inRun {
                        def review = readFile('artifacts/infrastructure-review.json')
                        def digest = review.readLines().find { it.contains('"plan_sha256"') }?.find(/[a-f0-9]{64}/)
                        if (!digest) { error('The saved destroy plan digest is missing') }
                        def expected = "DESTROY ${params.TARGET_PROVIDER}"
                        def approval = timeout(time: 15, unit: 'MINUTES') {
                            input(id: 'confirm-infra-destroy', message: "Review the destroy plan. Type ${expected} to confirm.\n${review}",
                                  ok: 'Confirm destroy', submitter: 'cloudfusion-infra-destroy', submitterParameter: 'APPROVED_BY',
                                  parameters: [string(name: 'CONFIRMATION', description: "Type ${expected} exactly")])
                        }
                        if (approval.CONFIRMATION != expected) { error('Destroy confirmation did not match the selected provider') }
                        env.CF_APPROVAL_ACTOR = approval.APPROVED_BY
                        env.CF_APPROVAL_SHA256 = digest
                        env.CF_DESTROY_CONFIRMATION = approval.CONFIRMATION
                    }
                }
            }
        }
        stage('Execute approved plan') {
            when { expression { params.INFRA_ACTION in ['apply', 'destroy'] } }
            steps { script { withInfraCredentials { inRun { infraStep('execute') } } } }
        }
    }
    post {
        always {
            script {
                inRun {
                    try {
                        if (fileExists('jenkins/scripts/infrastructure.py')) {
                            withEnv(["CF_JENKINS_OUTCOME=${currentBuild.currentResult}"]) {
                                infraStep('cleanup')
                            }
                        }
                    } finally {
                        try {
                            archiveArtifacts(artifacts: 'artifacts/infrastructure-result.json,artifacts/infrastructure-review.json',
                                             allowEmptyArchive: true)
                        } finally {
                            deleteDir()
                        }
                    }
                }
            }
        }
    }
}
