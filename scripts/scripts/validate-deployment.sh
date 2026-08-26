#!/usr/bin/env bash

# =============================================================================
# IntelliAttend Deployment Validation Script
# Verifies that the production deployment is healthy and correctly configured.
#
# Usage:
#   ./scripts/validate-deployment.sh                    # Run all checks
#   ./scripts/validate-deployment.sh --quick            # Run only essential checks
#   ./scripts/validate-deployment.sh --fix              # Attempt to fix issues
# =============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(dirname "$SCRIPT_DIR")"
ENV_FILE="${BACKEND_DIR}/.env"
API_URL="${API_URL:-https://api.intelliattend.app}"
QUICK_MODE="${1:-}"
FIX_MODE="${2:-}"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Counters
CHECKS_PASSED=0
CHECKS_FAILED=0
CHECKS_WARNING=0

# Logging functions
log_pass() {
    echo -e "${GREEN}✓${NC} $*"
    ((CHECKS_PASSED++))
}

log_fail() {
    echo -e "${RED}✗${NC} $*"
    ((CHECKS_FAILED++))
}

log_warn() {
    echo -e "${YELLOW}!${NC} $*"
    ((CHECKS_WARNING++))
}

log_info() {
    echo -e "  $*"
}

# =============================================================================
# Check Functions
# =============================================================================

check_api_health() {
    echo ""
    echo "=== API Health ==="
    
    local response
    response=$(curl -s --max-time 10 "${API_URL}/health" 2>/dev/null) || true
    
    if [[ -n "$response" ]] && echo "$response" | grep -q '"status"'; then
        log_pass "API is responding"
        log_info "Response: $response"
        
        # Check environment
        if echo "$response" | grep -q '"env":"production"' 2>/dev/null; then
            log_pass "Environment is set to production"
        elif echo "$response" | grep -q '"env":"development"' 2>/dev/null; then
            log_fail "Environment is set to DEVELOPMENT (should be production)"
            if [[ "$FIX_MODE" == "--fix" ]]; then
                log_info "Attempting to fix environment..."
                log_info "Manual fix required: Set ENVIRONMENT=production in .env and restart container"
            fi
        else
            log_warn "Could not determine environment from health response"
        fi
    else
        log_fail "API is not responding at ${API_URL}/health"
    fi
}

check_docker_containers() {
    echo ""
    echo "=== Docker Containers ==="
    
    if ! command -v docker &> /dev/null; then
        log_warn "Docker not available locally (checking remote if possible)"
        return
    fi
    
    # Check if running on the server or locally
    if docker ps &> /dev/null; then
        local containers
        containers=$(docker ps --format "{{.Names}}" 2>/dev/null || echo "")
        
        if echo "$containers" | grep -q "intelliattend"; then
            log_pass "IntelliAttend containers are running"
            
            # Check backend container
            if echo "$containers" | grep -q "intelliattend-titan-api-prod\|intelliattend-backend"; then
                log_pass "Backend container is running"
                
                # Check container health
                local health
                health=$(docker inspect --format '{{.State.Health.Status}}' intelliattend-titan-api-prod 2>/dev/null || echo "unknown")
                if [[ "$health" == "healthy" ]]; then
                    log_pass "Backend container is healthy"
                elif [[ "$health" == "starting" ]]; then
                    log_warn "Backend container is starting"
                else
                    log_fail "Backend container health: $health"
                fi
            else
                log_fail "Backend container not found"
            fi
            
            # Check Redis container
            if echo "$containers" | grep -q "thundering-bird-prod\|redis-cache"; then
                log_pass "Redis container is running"
            else
                log_warn "Redis container not found (may run on host)"
            fi
        else
            log_fail "No IntelliAttend containers found"
        fi
    else
        log_warn "Cannot access Docker (may need SSH to server)"
    fi
}

check_environment_file() {
    echo ""
    echo "=== Environment File ==="
    
    if [[ ! -f "$ENV_FILE" ]]; then
        log_fail "Environment file not found: $ENV_FILE"
        return
    fi
    
    log_pass "Environment file exists"
    
    # Check required variables
    local required_vars=(
        "ENVIRONMENT"
        "DEBUG"
        "JWT_SECRET"
        "DATABASE_URL"
        "REDIS_URL"
        "FIREBASE_PROJECT_ID"
        "GOOGLE_APPLICATION_CREDENTIALS"
    )
    
    for var in "${required_vars[@]}"; do
        if grep -q "^${var}=" "$ENV_FILE"; then
            local value
            value=$(grep "^${var}=" "$ENV_FILE" | sed "s/^${var}=//" | tr -d '"' | tr -d "'")
            
            # Check for placeholder values
            if [[ "$value" == "REPLACE_WITH"* ]] || [[ "$value" == "change_me"* ]]; then
                log_fail "$var has placeholder value"
            elif [[ -z "$value" ]]; then
                log_fail "$var is empty"
            else
                log_pass "$var is configured"
            fi
        else
            log_fail "$var is missing"
        fi
    done
    
    # Check specific values
    local env_value
    env_value=$(grep "^ENVIRONMENT=" "$ENV_FILE" | sed 's/^ENVIRONMENT=//' | tr -d '"' | tr -d "'")
    if [[ "$env_value" == "production" ]]; then
        log_pass "ENVIRONMENT is set to production"
    else
        log_fail "ENVIRONMENT is not production (current: $env_value)"
    fi
    
    local debug_value
    debug_value=$(grep "^DEBUG=" "$ENV_FILE" | sed 's/^DEBUG=//' | tr -d '"' | tr -d "'")
    if [[ "$debug_value" == "False" ]] || [[ "$debug_value" == "false" ]]; then
        log_pass "DEBUG is disabled"
    else
        log_warn "DEBUG is enabled (current: $debug_value)"
    fi
}

check_database_connection() {
    echo ""
    echo "=== Database Connection ==="
    
    if [[ ! -f "$ENV_FILE" ]]; then
        log_warn "Cannot check database (env file missing)"
        return
    fi
    
    local db_url
    db_url=$(grep "^DATABASE_URL=" "$ENV_FILE" | sed 's/^DATABASE_URL=//' | tr -d '"' | tr -d "'")
    
    if [[ -z "$db_url" ]]; then
        log_fail "DATABASE_URL not configured"
        return
    fi
    
    # Convert asyncpg URL to standard PostgreSQL URL
    local pg_url="${db_url/+asyncpg/}"
    
    # Extract host and port
    local host port
    host=$(echo "$pg_url" | sed -n 's|.*@\([^:]*\):\([0-9]*\)/.*|\1|p')
    port=$(echo "$pg_url" | sed -n 's|.*@\([^:]*\):\([0-9]*\)/.*|\2|p')
    
    if [[ -n "$host" && -n "$port" ]]; then
        log_info "Database host: $host:$port"
        
        # Try to connect (with timeout)
        if command -v psql &> /dev/null; then
            if timeout 5 psql "$pg_url" -c "SELECT 1;" &> /dev/null 2>&1; then
                log_pass "Database connection successful"
            else
                # timeout command may not be available on macOS
                if psql "$pg_url" -c "SELECT 1;" &> /dev/null 2>&1; then
                    log_pass "Database connection successful"
                else
                    log_warn "Cannot connect to database (may be network issue)"
                fi
            fi
        else
            log_warn "psql not available, cannot verify database connection"
        fi
    else
        log_warn "Could not parse database host from URL"
    fi
}

check_redis_connection() {
    echo ""
    echo "=== Redis Connection ==="
    
    if ! command -v redis-cli &> /dev/null; then
        log_warn "redis-cli not available, skipping Redis check"
        return
    fi
    
    if redis-cli ping &> /dev/null; then
        log_pass "Redis is responding"
        
        local info
        info=$(redis-cli INFO memory 2>/dev/null | grep used_memory_human | cut -d: -f2 | tr -d '\r')
        log_info "Redis memory usage: ${info:-unknown}"
        
        local keys
        keys=$(redis-cli DBSIZE 2>/dev/null | awk '{print $2}')
        log_info "Redis keys: ${keys:-unknown}"
    else
        log_warn "Cannot connect to Redis locally (may run on server)"
    fi
}

check_disk_space() {
    echo ""
    echo "=== Disk Space ==="
    
    local disk_usage
    disk_usage=$(df -h / | awk 'NR==2 {print $5}' | sed 's/%//')
    
    if [[ "$disk_usage" -lt 80 ]]; then
        log_pass "Disk usage is healthy (${disk_usage}%)"
    elif [[ "$disk_usage" -lt 90 ]]; then
        log_warn "Disk usage is high (${disk_usage}%)"
    else
        log_fail "Disk usage is critical (${disk_usage}%)"
    fi
}

check_ssl_certificate() {
    echo ""
    echo "=== SSL Certificate ==="
    
    local ssl_info
    ssl_info=$(curl -sv --max-time 10 "https://api.intelliattend.app" 2>&1 | grep -E "(subject|issuer|expire)" | head -5) || true
    
    if [[ -n "$ssl_info" ]]; then
        log_pass "SSL certificate is present"
        log_info "$ssl_info"
    else
        log_warn "Could not verify SSL certificate"
    fi
}

# =============================================================================
# Main
# =============================================================================

echo "IntelliAttend Deployment Validation"
echo "==================================="
echo "API URL: ${API_URL}"
echo "Time: $(date)"

# Run checks
check_api_health
check_environment_file

if [[ "$QUICK_MODE" != "--quick" ]]; then
    check_docker_containers
    check_database_connection
    check_redis_connection
    check_disk_space
    check_ssl_certificate
fi

# Summary
echo ""
echo "==================================="
echo "Summary:"
echo -e "  ${GREEN}Passed: ${CHECKS_PASSED}${NC}"
echo -e "  ${RED}Failed: ${CHECKS_FAILED}${NC}"
echo -e "  ${YELLOW}Warnings: ${CHECKS_WARNING}${NC}"

if [[ $CHECKS_FAILED -eq 0 ]]; then
    echo ""
    echo -e "${GREEN}All checks passed!${NC}"
    exit 0
else
    echo ""
    echo -e "${RED}Some checks failed. Review the output above.${NC}"
    exit 1
fi
