# frozen_string_literal: true

# Binders runs on the distro's packaged Ruby and gems (Ubuntu 26.04):
#
#   sudo apt install ruby ruby-sinatra ruby-rackup ruby-webrick ruby-erubi \
#     ruby-activerecord ruby-sqlite3 ruby-pg ruby-bcrypt ruby-rack-test ruby-minitest
#
# This Gemfile pins the same versions for anyone who prefers Bundler.
source "https://rubygems.org"

ruby ">= 3.3"

gem "activerecord", "~> 7.2"
gem "activesupport", "~> 7.2"
gem "bcrypt", "~> 3.1"
gem "erubi", "~> 1.13"
gem "rackup", "~> 2.3"
gem "sinatra", "~> 4.2"
gem "webrick", "~> 1.9"

gem "pg", "~> 1.6"        # when DATABASE_URL=postgres://...
gem "sqlite3", "~> 1.7"   # default

# Optional: the omnibar's free-form AI and the message filter's tone check.
# Without it (or without ANTHROPIC_API_KEY) the built-in commands still work.
gem "anthropic", "~> 2.14", require: false

group :test do
  gem "minitest", "~> 5.26"
  gem "rack-test", "~> 2.2"
end
