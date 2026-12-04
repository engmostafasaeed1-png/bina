variable "compartment_id" {
  type = string
}

variable "images" {
  description = "Repositories to create (the image names scripts/node.sh pulls)."
  type        = list(string)
  default     = ["manara-backend", "manara-frontend"]
}

variable "repo_prefix" {
  description = "Optional path prefix inside the namespace, for example \"project3dai\". Empty = none."
  type        = string
  default     = "project3dai"
}

variable "immutable_tags" {
  type    = bool
  default = true
}

variable "tags" {
  type    = map(string)
  default = {}
}
